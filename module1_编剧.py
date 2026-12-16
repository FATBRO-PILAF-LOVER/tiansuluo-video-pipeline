# -*- coding: utf-8 -*-
"""模块 1：LLM 编剧 — 根据主题生成 Zealman H3 结构化视频剧本

经过阶段 A 联调，确认了真实工作流（ZealmanH3PickReferenceMedia）的提示词
不是简单的分镜 JSON，而是一段结构化剧本，包含以下段落：
  subject_definitions  —— 角色/场景 ↔ 参考图绑定 + 详细外貌描述
  summary              —— 一句话概括整段视频
  retention_analysis   —— 逐角色一致性保持分析（一致性核心）
  detailed_description —— [Shot N] 分镜，带时间戳、台词 <d>[Chinese]...</d>
  overall_soundscape   —— 环境音描述
  non_diegetic_music   —— 配乐描述

本模块让 LLM 直接产出这个 Zealman 格式（结构化文本比 JSON 更自然，
且"角色↔图片绑定"天然支持多图一致性）。
"""

import json
import re
import time
from openai import OpenAI

import config


_FORMAT = f"""为 MiniMax H3 撰写可独立生成的 Zealman 视频剧本。
主角 {config.CHARACTER_NAME}。{config.CHARACTER_ANCHOR}
{config.CONSISTENCY_EMPHASIS}
{config.CONTENT_REDLINE}
使用下列六个英文标题，画面描述用英文，台词按用户要求。每段时间从零开始。

subject_definitions:
按 <Subject 1> 等编号描述主体。只按实际参考图顺序绑定 <Picture N>，区分角色、道具和环境。不要假设不同图片都是同一角色。
summary:
[reference generation] Create a N-second cinematic video ... 用实际秒数和一句话概述。
retention_analysis:
按主体列出出现的 [Shot N] 和 fully_preserved 特征。
detailed_description:
写明风格，[Shot 1] 起按时间顺序描述动作、运镜和转场，标时间如 At 00:03.300。中文对白用 <d>[Chinese] 台词</d>。
overall_soundscape:
环境音与音效。
non_diegetic_music:
配乐或无配乐。
"""
SYSTEM_PROMPT = _FORMAT + f"只输出一份纯文本剧本，{config.TOTAL_DURATION_MIN}–{config.TOTAL_DURATION_MAX} 秒，2–5 个镜头。"
STORY_SYSTEM_PROMPT = _FORMAT + f"""
按情节拆成 {config.STORY_SEGMENT_MIN}–{config.STORY_SEGMENT_MAX} 段，场景、动作和角色跨段衔接。
每段 {config.STORY_SEGMENT_DURATION_MIN}–{config.STORY_SEGMENT_DURATION_MAX} 秒，总计最多 {config.STORY_TOTAL_DURATION_MAX} 秒。
只输出 JSON 对象，含 story_title、total_segments、segments。segments 按时间排序，
每项包含 id（从 1 开始）、duration_sec（整数）、summary（中文一句话）和 prompt（上述完整六段剧本，换行用 \\n 转义）。
"""


def _reference_hint(count, kinds=None):
    if not count:
        return "无参考图，用文字定义主体，不写任何图片编号。"
    if kinds:
        return "按以下顺序绑定，具体对象以用户描述为准：" + "，".join(
            f"<Picture {i}> {'环境' if k == 'env' else '角色或道具'}"
            for i, k in enumerate(kinds, 1))
    return f"共 {count} 张图，只能按顺序从 <Picture 1> 绑定到 <Picture {count}>。"


def _complete(system, user, instance_uuid):
    import httpx
    url = config.LLM_BASE_URL
    if not url:
        import llm_tunnel
        url = llm_tunnel.ensure_tunnel(instance_uuid=instance_uuid)
    with OpenAI(base_url=url, api_key=config.LLM_API_KEY, timeout=600, max_retries=0,
                http_client=httpx.Client(trust_env=bool(config.LLM_BASE_URL), timeout=600)) as client:
        resp = client.chat.completions.create(
            model=config.LLM_MODEL,
            messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
            temperature=0.8,
        )
    text = (resp.choices[0].message.content or "").strip()
    if not text or resp.choices[0].finish_reason == "length":
        raise ValueError("编剧结果为空或被截断，请缩短输入后重试")
    return text


def generate_script(theme, ref_image_count=0, *, kinds=None, instance_uuid=None, duration=None):
    hint = _reference_hint(ref_image_count, kinds)
    duration_hint = f"\n全片时长 {duration} 秒。" if duration else ""
    return _complete(SYSTEM_PROMPT, f"创作主题：{theme}\n{hint}{duration_hint}", instance_uuid)


def parse_script_to_segments(script: str) -> dict:
    """把剧本全文解析成结构化 dict（供调度层使用）。

    返回：
    {
      "script": 完整剧本文本（直接交给 Zealman 节点）,
      "duration_sec": 从 summary 估算的总时长（若无法解析则用配置默认）,
      "subject_count": 参考图绑定数量,
      "shot_count": [Shot] 分镜数,
    }
    """
    # 估算时长：匹配 "N-second"
    dur = config.TOTAL_DURATION_MIN
    m = re.search(r"(\d+)\s*-?\s*second", script, re.I)
    if m:
        dur = max(config.TOTAL_DURATION_MIN,
                  min(config.TOTAL_DURATION_MAX, int(m.group(1))))

    # 统计 subject 数量（只在 subject_definitions 段落里，避免 retention 重复计数）
    subject_count = 0
    m_subject = re.search(r"subject_definitions:(.*?)(?:\n\n|\nsummary:)", script, re.DOTALL | re.I)
    if m_subject:
        subject_count = len(re.findall(r"<Subject\s+\d+>", m_subject.group(1)))

    # 统计 shot 数量（只在 detailed_description 段落里）
    shot_count = 0
    m_shot = re.search(r"detailed_description:(.*?)(?:\n\noverall_soundscape:|\Z)", script, re.DOTALL | re.I)
    if m_shot:
        shot_count = len(re.findall(r"\[Shot\s+\d+\]", m_shot.group(1)))

    return {
        "script": script,
        "duration_sec": dur,
        "subject_count": subject_count,
        "shot_count": shot_count,
    }


def save_script(script: str, path=None) -> str:
    """把剧本存为 .txt，返回路径。"""
    if path is None:
        ts = time.strftime("%Y%m%d_%H%M%S")
        path = f"{config.PROMPTS_DIR}/script_{ts}.txt"
    with open(path, "w", encoding="utf-8") as f:
        f.write(script)
    return path


# ============ 故事模式：大纲 → 拆段 ============

def generate_story_segments(outline, ref_image_count=0, *, kinds=None, instance_uuid=None):
    hint = _reference_hint(ref_image_count, kinds)
    return _parse_story_json(_complete(STORY_SYSTEM_PROMPT, f"故事大纲：{outline}\n{hint}", instance_uuid))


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


def _parse_story_json(content: str) -> dict:
    """把 LLM 返回的内容解析成故事分段 dict，容错处理 markdown 代码块等杂质。"""
    # 去掉可能的 markdown 代码块包裹
    text = content.strip()
    if text.startswith("```"):
        # 去掉首行 ```json 和末尾 ```
        lines = text.split("\n")
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        text = "\n".join(lines).strip()

    # 尝试直接解析
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        # 尝试提取第一个 { 到最后一个 } 之间的内容
        start = text.find("{")
        end = text.rfind("}")
        if start == -1 or end == -1 or end <= start:
            raise ValueError(f"LLM 返回内容不是有效 JSON：{content[:200]}")
        data = json.loads(text[start:end + 1])

    segments = data.get("segments", [])
    if not segments:
        raise ValueError("LLM 未返回任何分段（segments 为空）")

    validate_segments(segments)
    total = len(segments)
    normalized = [dict(seg, id=i, summary=str(seg.get("summary") or ""))
                  for i, seg in enumerate(segments, 1)]
    return {
        "story_title": data.get("story_title") or "未命名故事",
        "total_segments": total,
        "segments": normalized,
    }


if __name__ == "__main__":
    s = generate_script("天素罗在草地上被一阵风吹得滚来滚去", ref_image_count=3)
    print(s)
