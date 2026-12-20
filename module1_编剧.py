"""Turn a theme into one film plan. Expand each beat to a standalone H3 prompt."""
import json
import re
import time
from pathlib import Path

import cast
import config
import story_timing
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


# Only the local engine enforces a JSON schema. A single clip needs no story
# title, recurring motif, multi-shot arc or intermediate continuity plan.
_SINGLE_FIELDS = ("summary", "setting", "start_frame", "action", "camera", "end_frame", "sound")
_SINGLE_DIRECTOR = """Direct ONE continuous video shot. Answer only the requested JSON.
summary: one short Chinese sentence, using the supplied names. Other fields: concise English.
Keep exact actors, order, direction, repetitions and anatomy. Keep props separate unless asked.
Treat multiple views as one identity. Follow requested counts. For repeated objects match each to its source. Refer to <Subject 1> etc, never Picture tags.
setting: place and style. start_frame: visible positions before the action. action: 20–45 words describing the requested movement only. camera: framing and one move at most. end_frame: final positions after the action. sound: synchronized audio. No captions or speech unless requested."""


def _single_plan(raw):
    try:
        obj = json.loads(raw)
    except (ValueError, TypeError) as exc:
        raise ValueError("本机编剧没有返回完整的单片剧本") from exc
    if not isinstance(obj, dict):
        raise ValueError("单片剧本格式错误")
    # A custom local endpoint may still implement the original story schema.
    if "segments" in obj:
        return _parse_plan(raw, 1)
    fields = {k: _clean_text(obj.get(k), k) for k in _SINGLE_FIELDS}
    return {"title": fields["summary"], "setting": fields.pop("setting"), "motif": "",
            "start_frame": fields.pop("start_frame"), "segments": [fields]}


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
The user supplies a theme, a cast and a timeline. Preserve the cast exactly. Multiple views on one sheet show one identity. Follow requested counts. Match each repeated object to its own reference. Respect the physical limits in the description.
Use the exact order, actor, cause and number of events in the story. Every requested one-time action belongs to ONE segment in the entire film. When it is over, describe only its settled result. A change of framing, distance or point of view can advance the story without adding another action. Keep the cast's physical capabilities separate from the actual plot.
Keep each prop and each character physically separate unless the story requires contact. Keep the full face and the important prop inside the frame. Preserve the same side of the action axis across continuous shots. Do not reveal a later result in the setting, object description or earlier shots. Describe one camera movement at most per shot.
Write only title and summary in simplified Chinese. All visual instructions in concise English.
Fields: title, setting (permanent location and visual style only), motif (unchanging shape, material and relative size only), start_frame (composition immediately BEFORE the first action), segments (an array in order).
Each segment must have summary (one sentence in Chinese), action (one continuous clear action with cause and effect, 25–50 English words), camera (a shot size and one natural movement), end_frame (exact visible positions of subject and object needed for the next shot), sound (synced sound effects).
Use <Subject 1> etc for referenced subjects in the English fields. Use the exact supplied name in Chinese summaries. No direct Picture tags. No scene titles, frame borders or subtitles. Honor requested speech and language. Otherwise no dialogue. Each clip begins exactly where the previous clip ended. Write actions as successive changes in position, scale, direction or light. One key action per clip. If an object changes size or position, the end_frame must show its new state and the next clip must respect this. End by showing the final result already achieved in a wider composition. Avoid conflicting camera directions."""


def _arc(count):
    if count == 1:
        return ["One complete action, visible reaction and a natural ending."]
    if count == 2:
        return ["Setup and discovery, still unresolved.", "Take action, resolve and show the consequence."]
    return (["Establish the starting state. Show the first movement in the story."]
            + ["Advance toward the trigger. Show a new intermediate state, keeping the outcome pending." for _ in range(count-3)]
            + ["Show the trigger and its direct effect. Reserve the final reaction for the next clip.",
               "Show the requested final reaction exactly once. If it already happened, pull back to reveal its result instead."])


def timeline_cues(cues, count):
    """Keep empty slots in place. A cue belongs to one shot, never the entire film."""
    if not cues:
        return []
    if not isinstance(cues, list) or len(cues) != count or any(not isinstance(c, str) for c in cues):
        raise ValueError("指定剧情需要与分段数量一致，留空的段落由编剧补全")
    lines = [" ".join(c.split()) for c in cues]
    if any(len(c) > 160 for c in lines):
        raise ValueError("每段指定剧情最多 160 个字，请保留关键动作或画面")
    return lines if any(lines) else []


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


def _finished_segments(text):
    """Count only fully decoded segment objects, including when text contains braces."""
    match = re.search(r'(?<!\\)"segments"\s*:\s*\[', text)
    if not match:
        return 0
    data, n = text[match.end():].lstrip(), 0
    decoder = json.JSONDecoder()
    while data.startswith("{"):
        try:
            item, end = decoder.raw_decode(data)
        except ValueError:
            break
        if not isinstance(item, dict) or not item.get("action"):
            break
        n += 1
        data = data[end:].lstrip()
        if not data.startswith(","):
            break
        data = data[1:].lstrip()
    return n


def shot_lengths(count, seconds, durations=None, *, long_story=False):
    """A timing plan is authoritative for the writer, rendering and billing preflight."""
    if type(count) is not int or not config.STORY_SEGMENT_MIN <= count <= config.STORY_SEGMENT_MAX:
        raise ValueError("故事需要 2–6 段")
    values = durations if durations else [seconds] * count
    if not isinstance(values, list) or len(values) != count:
        raise ValueError("逐段时长的数量须与分段数量一致")
    low, high = config.STORY_SEGMENT_DURATION_MIN, config.STORY_SEGMENT_DURATION_MAX
    if high < low:
        raise ValueError("当前工作流的时长上限低于连续故事的单段下限")
    for index, duration in enumerate(values, 1):
        if type(duration) is not int or not low <= duration <= high:
            raise ValueError(f"第 {index} 段时长必须为 {low}–{high} 整秒")
    story_timing.check_total(sum(values), long_story=long_story)
    return values


def _draft(theme, entries, count, seconds, ratio, instance_uuid, cues=None, progress=None, durations=None):
    rows = cast.definitions(entries, theme)
    visuals = cast.appearance_lines(entries)
    single = count == 1 and writer.provider() == "local"
    system = _SINGLE_DIRECTOR if single else _DIRECTOR
    if any(_is_default_subject(row) for row in rows):
        system += ("\n安全约束（不要把安全示例写进故事）：" + config.CONTENT_REDLINE
                   + "\n" + config.CHARACTER_NAME + " 的动作边界（只有剧情需要才做）：" + config.ACTION_GUIDE)
    if single:
        user = json.dumps({"story_idea": theme, "cast_and_location": rows+visuals,
                           "delivery": f"{seconds}s, {ratio}"}, ensure_ascii=False)
        raw = writer.complete(system, user, instance_uuid=instance_uuid,
                              schema=_object(dict.fromkeys(_SINGLE_FIELDS, {"type":"string"})),
                              on_text=(lambda text: progress(len(text), 0)) if progress else None)
        plan = _single_plan(raw)
        fixes = _align_actions(plan, rows)
        return {**_render(plan, rows, seconds, ratio, visuals=visuals), "adjustments": fixes}
    if count > 1:
        system += ("\n连续镜头必须保持事件顺序。先在心中分清起始状态、触发动作和结果。"
                   "setting 和 motif 只写不变的环境与材质，不写会变化的亮灭、开合、姿态或位置。"
                   "在 start_frame 明确故事起点。触发前的每个 end_frame 都必须保持原状态，"
                   "不能提前出现结果。summary、action 与 end_frame 必须相符。"
                   "用能看见的材质、颜色和位置写清当前状态，避免提前写出变化后的形态。"
                   "若主角只是观察者，保持距离，不能主动碰触道具或改变事件的原因。"
                   "主题中‘一次’‘一下’指整部影片只发生一次。最后的反应留到最后一段，之前只铺垫。"
                   "上一段做过的动作在下一段只描述完成后的静态姿势。若原文有指定分段，严格按指定分段。"
                   "‘最后’发生的事件只在末段出现。谁在前、谁跟随、谁触发变化都要与主题一致。")
    arc = _arc(count)
    if cues:
        system += ("\n时间表中标有【指定】的分段按用户规定执行，优先于一般叙事节奏。"
                   "其余分段只补足过渡，不能提前、重复或撤销指定事件。")
        arc = ["【指定】" + cue if cue else "Bridge the specified shots in chronological order."
               for cue in cues]
    timing = (", ".join(f"clip {i}: {sec}s" for i, sec in enumerate(durations, 1))
              if durations else f"{seconds}s each")
    user = json.dumps({
        "story_idea": theme,
        "cast_and_location": rows+visuals,
        "timeline": {str(i): task for i, task in enumerate(arc, 1)},
        "continuity": "Follow the user's specified timing first. Describe the result of each event only after it happens. No invented contact, impacts or extra reactions.",
        "delivery": f"{count} clips, {timing}, {ratio}. Chinese titles and summaries. All other fields in English.",
    }, ensure_ascii=False)
    def on_text(text):
        progress(len(text), min(count, _finished_segments(text)))

    raw = writer.complete(system, user, instance_uuid=instance_uuid, schema=_schema(count),
                          on_text=on_text if progress else None)
    plan = _parse_plan(raw, count)
    fixes = _align_actions(plan, rows)
    return {**_render(plan, rows, seconds, ratio, durations=durations, visuals=visuals), "adjustments": fixes}


_COUNT_RULE = ("Follow the number requested in the action. Each repeated object keeps its reference shape "
               "and internal details. Do not show extra actors, text or turnaround views.")


def with_visuals(script, lines):
    """Update only the studio's own image guidance. Never touch existing jobs or raw submissions."""
    if not lines:
        return script
    script = script.replace("Show only the actual scene, with no text, no duplicate subjects or turnarounds.", _COUNT_RULE)
    script = re.sub(r"(?m)^Visual match: <Subject \d+> .*? = <Picture \d+>\. .*\n", "", script)
    block = "\n".join(lines) + "\n"
    for marker in ("retention_analysis:\n", "detailed_description:\n"):
        if marker in script:
            return script.replace(marker, marker+block, 1)
    return block + script


def _render(plan, definitions, seconds, ratio, *, durations=None, visuals=()):
    start = plan["start_frame"]
    segments = []
    settings = plan["setting"]
    cast_block = "\n".join(definitions) or "Use only the subjects in the action."
    retention = "\n".join(
        row.split(">")[0] + "> (appears in [Shot 1]): fully_preserved - preserve the defined features, materials and colors."
        for row in definitions if row.startswith("<Subject "))
    for i, beat in enumerate(plan["segments"], 1):
        length = durations[i-1] if durations else seconds
        end = beat["end_frame"]
        # Later beats describe the object's new position and apparent size. Repeating its
        # initial scale here made distant objects jump back into the foreground.
        context = (settings + " " + plan["motif"]).strip() if i == 1 else settings
        script = f"""subject_definitions:
{cast_block}

summary:
[reference generation] Create a {length}-second cinematic video, {ratio}. {beat['summary']}

retention_analysis:
{retention}\nPreserve character proportions, face, colors and materials. Follow the changing distance and scale in the action. {_COUNT_RULE}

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
        segments.append({"id": i, "duration_sec": length, "summary": beat["summary"],
                         "opening": start, "ending": end, "prompt": with_visuals(script, visuals)})
        start = end
    return {"story_title": plan["title"], "total_segments": len(segments),
            "setting": plan["setting"], "motif": plan["motif"], "segments": segments}


def generate_script(theme, ref_image_count=0, *, kinds=None, instance_uuid=None,
                    duration=None, entries=None, ratio="9:16", progress=None):
    if entries is None:
        entries = cast.for_count(ref_image_count, kinds)
    duration = duration or config.TOTAL_DURATION_MIN
    if not 1 <= duration <= config.TOTAL_DURATION_MAX:
        raise ValueError(f"单片时长必须在 1–{config.TOTAL_DURATION_MAX} 秒间")
    result = _draft(theme, entries, 1, duration, ratio, instance_uuid, progress=progress)
    return result["segments"][0]["prompt"]


def generate_story_segments(outline, ref_image_count=0, *, kinds=None, instance_uuid=None,
                            entries=None, count=3, seconds=6, ratio="9:16", cues=None, progress=None,
                            durations=None, long_story=False):
    if entries is None:
        entries = cast.for_count(ref_image_count, kinds)
    shot_lengths(count, seconds, durations, long_story=long_story)
    cues = timeline_cues(cues, count)
    result = _draft(outline, entries, count, seconds, ratio, instance_uuid, cues, progress, durations)
    validate_segments(result["segments"], long_story=long_story)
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


def validate_segments(segments, *, long_story=False):
    if not isinstance(segments, list) or not config.STORY_SEGMENT_MIN <= len(segments) <= config.STORY_SEGMENT_MAX:
        raise ValueError("故事需要 2–6 段")
    values = []
    for i, seg in enumerate(segments, 1):
        if not isinstance(seg, dict) or not isinstance(seg.get("prompt"), str) or not seg["prompt"].strip():
            raise ValueError(f"第 {i} 段缺少剧本")
        duration = seg.get("duration_sec")
        values.append(duration)
        check_duration_header(seg["prompt"], duration, f"第 {i} 段")
    shot_lengths(len(values), None, values, long_story=long_story)


def check_duration_header(script, seconds, label="单片"):
    # Only interpret the workbench's own header. The user's prose is opaque.
    declared = re.findall(r"^\[reference generation\] Create a (\d+)-second cinematic video,", script, re.M)
    if seconds is not None and any(int(x) != seconds for x in declared):
        raise ValueError(f"{label}提示词中的时长和所选秒数不一致，请核对后再生成")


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
