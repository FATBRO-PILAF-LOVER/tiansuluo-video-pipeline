"""Turn a theme into one film plan. Expand each beat to a standalone H3 prompt."""
import json
import re
import time
from pathlib import Path

import cast
import config
import writer


def _object(fields):
    return {"type": "object", "properties": fields, "required": list(fields),
            "additionalProperties": False}


def _schema(count):
    text = {"type": "string"}
    shot = _object(dict.fromkeys(("summary", "action", "camera", "end_frame", "sound"), text))
    return _object({"title": text, "setting": text, "motif": text, "start_frame": text,
                    "segments": {"type": "array", "items": shot,
                                 "minItems": count, "maxItems": count}})


def _clean_text(value, field):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"编剧没有返回有效的 {field}")
    value = re.sub(r"\{\d+\}", "", value)
    value = re.sub(r"(?<!<)\bSubject\s+(\d+)\b(?!>)", r"<Subject \1>", value, flags=re.I)
    if not value.strip() and field == "start_frame":
        return "Start on the subject in its natural surroundings."
    if not value.strip():
        raise ValueError(f"请补充 {field} 的实际内容")
    return " ".join(value.split())


def _parse_plan(raw, count):
    try:
        obj = json.loads(raw[raw.index("{"):raw.rindex("}")+1])
    except (ValueError, TypeError) as exc:
        raise ValueError("编剧没有返回完整的分镜 JSON，可简化主题再试") from exc
    if not isinstance(obj, dict) or not isinstance(obj.get("segments"), list) or len(obj["segments"]) != count:
        raise ValueError(f"编剧分段数量不正确，应为 {count} 段")
    for field in ("title", "setting", "motif", "start_frame"):
        obj[field] = _clean_text(obj.get(field), field)
    actions = set()
    for beat in obj["segments"]:
        if not isinstance(beat, dict):
            raise ValueError("分镜内容格式错误")
        for field in ("summary", "action", "camera", "end_frame", "sound"):
            beat[field] = _clean_text(beat.get(field), field)
        action = beat["action"].casefold()
        if action in actions:
            raise ValueError("编剧生成了重复的分镜，已停止提交")
        actions.add(action)
    return obj


_DIRECTOR = """You direct short original films with visually distinct, causal beats. Output a single valid JSON object only.
The user supplies a theme, a cast and a timeline. Preserve the cast exactly. The same character may appear at several angles on one reference sheet. Show one copy per character. Respect the physical limits in the description.
Plan the whole arc BEFORE writing the shots. Each segment must advance the plot with a new visible event. Reserve the biggest action for the assigned climax, then show its consequence. Never resolve the story early. Never pad time by repeating a reaction. Follow the specified sequence.
Keep each prop and each character physically separate. Keep the full face and the important prop inside the frame. Preserve the same side of the action axis across continuous shots. Do not reveal the result of a later event in the setting, the object description or an earlier shot. The last shot must contain a new visible consequence, not a freeze frame. Describe one camera movement at most per shot.
Write only title and summary in simplified Chinese. All visual instructions in concise English.
Fields: title, setting (static location, style, light and colors only), motif (describe only object appearance, material and relative size, never a fixed position), start_frame (composition immediately BEFORE the first action), segments (an array in order).
Each segment must have summary (one sentence in Chinese), action (one continuous clear action with cause and effect, 25–50 English words), camera (a shot size and one natural movement), end_frame (exact visible positions of subject and object needed for the next shot), sound (synced sound effects).
Use <Subject 1> etc for referenced subjects in the English fields. Use the exact supplied name in Chinese summaries. No direct Picture tags. No scene titles, frame borders or subtitles. Honor requested speech and language. Otherwise no dialogue. Each clip begins exactly where the previous clip ended. Write actions as successive changes in position, scale, direction or light. One key action per clip. If an object changes size or position, the end_frame must show its new state and the next clip must respect this. End by showing the final result already achieved in a wider composition. Avoid conflicting camera directions."""


def _arc(count):
    if count == 1:
        return ["One complete action, visible reaction and a natural ending."]
    if count == 2:
        return ["Setup and discovery, still unresolved.", "Take action, resolve and show the consequence."]
    return (["Reveal the setting and goal. Discovery only, no solution yet."]
            + ["A distinct new attempt or obstacle. The goal is still out of reach. End immediately BEFORE the next change." for _ in range(count-3)]
            + ["Climax: show the requested cause and its first visible effect. Keep the original actor and trigger.",
               "Payoff: show a visible consequence and a new physical reaction. Do not repeat the climax or reset."])


def _is_default_subject(row):
    name = re.escape(config.CHARACTER_NAME)
    return bool(re.match(rf"^<Subject \d+> is {name}(?: in <Picture \d+>)?\.", row))


def _align_actions(plan, definitions):
    """Apply explicit per-character substitutions to the writer's draft only, never user edits."""
    people = [line for line in definitions if " is the location in " not in line]
    changes = []
    if len(people) == 1 and _is_default_subject(people[0]):
        for i, beat in enumerate(plan["segments"], 1):
            for field in ("summary", "action", "end_frame", "camera"):
                for old, new in config.ACTION_REPLACEMENTS.items():
                    if old and old in beat[field]:
                        beat[field] = beat[field].replace(old, new)
                        changes.append(f"第 {i} 段将「{old}」调整为「{new}」")
    return changes


def _draft(theme, entries, count, seconds, ratio, instance_uuid):
    rows = cast.definitions(entries, theme)
    system = _DIRECTOR
    if any(_is_default_subject(row) for row in rows):
        system += ("\n安全约束（不要把安全示例写进故事）：" + config.CONTENT_REDLINE
                   + "\n" + config.CHARACTER_NAME + " 的动作边界（只有剧情需要才做）：" + config.ACTION_GUIDE)
    if count > 1:
        system += ("\n连续镜头必须保持事件顺序。先在心中分清起始状态、触发动作和结果。"
                   "setting 和 motif 只写不变的环境与材质，不写会变化的亮灭、开合、姿态或位置。"
                   "在 start_frame 明确故事起点。触发前的每个 end_frame 都必须保持原状态，"
                   "不能提前出现结果。summary、action 与 end_frame 必须相符。"
                   "严格按主题指定的因果关系拍摄。若主角只是观察者，保持距离，不能主动碰触道具或改变事件的原因。")
    user = json.dumps({
        "story_idea": theme,
        "cast_and_location": rows,
        "timeline": {str(i): task for i, task in enumerate(_arc(count), 1)},
        "continuity": "Keep the cause, actor and order in story_idea. Never invent contact, pushing or impacts. No added effects.",
        "delivery": f"{count} clips, {seconds}s each, {ratio}. Chinese titles and summaries. All other fields in English.",
    }, ensure_ascii=False)
    raw = writer.complete(system, user, instance_uuid=instance_uuid, schema=_schema(count))
    plan = _parse_plan(raw, count)
    fixes = _align_actions(plan, rows)
    return {**_render(plan, rows, seconds, ratio), "adjustments": fixes}


def _render(plan, definitions, seconds, ratio):
    start = plan["start_frame"]
    segments = []
    settings = plan["setting"]
    cast_block = "\n".join(definitions) or "Use only the subjects in the action."
    retention = "\n".join(
        row.split(">")[0] + "> (appears in [Shot 1]): fully_preserved - preserve the defined features, materials and colors."
        for row in definitions if row.startswith("<Subject "))
    for i, beat in enumerate(plan["segments"], 1):
        end = beat["end_frame"]
        # Later beats describe the object's new position and apparent size. Repeating its
        # initial scale here made distant objects jump back into the foreground.
        context = (settings + " " + plan["motif"]) if i == 1 else settings
        script = f"""subject_definitions:
{cast_block}

summary:
[reference generation] Create a {seconds}-second cinematic video, {ratio}. {beat['summary']}

retention_analysis:
{retention}\nPreserve character proportions, face, colors and materials. Follow the changing distance and scale in the action. Show only the actual scene, with no text, no duplicate subjects or turnarounds.

detailed_description:
{context}
[Shot 1] {beat['camera']}
Opening composition: {start}
Action: {beat['action']}
Final composition: {end}

overall_soundscape:
{beat['sound']}

non_diegetic_music:
None, natural synchronous sound only."""
        segments.append({"id": i, "duration_sec": seconds, "summary": beat["summary"],
                         "opening": start, "ending": end, "prompt": script})
        start = end
    return {"story_title": plan["title"], "total_segments": len(segments),
            "setting": plan["setting"], "motif": plan["motif"], "segments": segments}


def generate_script(theme, ref_image_count=0, *, kinds=None, instance_uuid=None,
                    duration=None, entries=None, ratio="9:16"):
    if entries is None:
        entries = cast.for_count(ref_image_count, kinds)
    duration = duration or config.TOTAL_DURATION_MIN
    if not 1 <= duration <= config.TOTAL_DURATION_MAX:
        raise ValueError(f"单片时长必须在 1–{config.TOTAL_DURATION_MAX} 秒间")
    result = _draft(theme, entries, 1, duration, ratio, instance_uuid)
    return result["segments"][0]["prompt"]


def generate_story_segments(outline, ref_image_count=0, *, kinds=None, instance_uuid=None,
                            entries=None, count=3, seconds=6, ratio="9:16"):
    if entries is None:
        entries = cast.for_count(ref_image_count, kinds)
    if not config.STORY_SEGMENT_MIN <= count <= config.STORY_SEGMENT_MAX:
        raise ValueError("故事需要 2–6 段")
    if not config.STORY_SEGMENT_DURATION_MIN <= seconds <= config.STORY_SEGMENT_DURATION_MAX:
        raise ValueError("每段需要 4–10 秒")
    if count * seconds > config.STORY_TOTAL_DURATION_MAX:
        raise ValueError("故事总时长不能超过 48 秒")
    result = _draft(outline, entries, count, seconds, ratio, instance_uuid)
    validate_segments(result["segments"])
    return result


def parse_script_to_segments(script):
    m = re.search(r"(\d+)\s*-?\s*second", script, re.I)
    duration = min(config.TOTAL_DURATION_MAX, max(1, int(m[1]))) if m else config.TOTAL_DURATION_MIN
    return {"script": script, "duration_sec": duration,
            "subject_count": len(set(re.findall(r"<Subject\s+(\d+)>", script))),
            "shot_count": len(set(re.findall(r"\[Shot\s+(\d+)\]", script)))}


def save_script(script, path=None):
    if path is None:
        path = Path(config.PROMPTS_DIR) / f"script_{time.time_ns()}.txt"
    Path(path).write_text(script, encoding="utf8")
    return str(path)


def validate_segments(segments):
    if not isinstance(segments, list) or not config.STORY_SEGMENT_MIN <= len(segments) <= config.STORY_SEGMENT_MAX:
        raise ValueError("故事需要 2–6 段")
    total = 0
    for i, seg in enumerate(segments, 1):
        if not isinstance(seg, dict) or not isinstance(seg.get("prompt"), str) or not seg["prompt"].strip():
            raise ValueError(f"第 {i} 段缺少剧本")
        duration = seg.get("duration_sec")
        if type(duration) is not int or not config.STORY_SEGMENT_DURATION_MIN <= duration <= config.STORY_SEGMENT_DURATION_MAX:
            raise ValueError(f"第 {i} 段时长必须为 4–10 整秒")
        total += duration
    if total > config.STORY_TOTAL_DURATION_MAX:
        raise ValueError(f"故事共 {total} 秒，超过 {config.STORY_TOTAL_DURATION_MAX} 秒上限")


def attach_start_frame(script, number):
    """Use the previous clip's actual final image as an additional composition reference."""
    label = f"<Picture {number}>"
    anchor = f"{label} is the first frame of [Shot 1] and shows the exact scene at the preceding cut."
    if "subject_definitions:" in script:
        script = script.replace("subject_definitions:", f"subject_definitions:\n{anchor}", 1)
    else:
        script = f"subject_definitions:\n{anchor}\n\n" + script
    if "retention_analysis:" in script:
        script = script.replace("retention_analysis:",
            f"retention_analysis:\n{label} ([Shot 1] first frame): fully_preserved - continue the pose, scale, background and lighting.", 1)
    start = f"The shot begins from {label}. Continue forward in time without replaying the preceding action."
    if "detailed_description:" in script:
        return script.replace("detailed_description:", f"detailed_description:\n{start}", 1)
    return script + "\n" + start
