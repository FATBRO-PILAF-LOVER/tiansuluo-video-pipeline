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


SYSTEM_PROMPT = f"""你是一位专业的 AI 视频剧本导演，专为 MiniMax H3（参考图生视频）工作流撰写结构化剧本。

【主角设定——必须严格遵守，这是全片成败关键】
主角：{config.CHARACTER_ANCHOR}

【角色一致性铁律——每一个镜头、每一句描述都要反复强调】
{config.CONSISTENCY_EMPHASIS}

【内容红线——必须遵守】
{config.CONTENT_REDLINE}

【输出格式——严格按以下英文标题分段的纯文本，不要用 markdown 标题符号】

subject_definitions:
<Subject 1> is the {config.CHARACTER_NAME} in <Picture 1>, with ...（描述主角外貌时必须强调其反特征：毛绒球体，不是鸡不是鸭，没有嘴/翅膀/尾巴/鼻子/手/脚趾，若有多张不同角度的定妆图，可分别绑定 <Picture 1>/<Picture 2> 等）
（若有场景/其他角色，继续 <Subject 2>、<Subject 3>... 每个 Subject 绑定一张 <Picture N>）

summary:
[reference generation] Create a {config.TOTAL_DURATION_MIN}-{config.TOTAL_DURATION_MAX}-second cinematic video ...（一句话概括整段视频）

retention_analysis:
<Subject 1> (appears in [Shot 1], [Shot 2]...): fully_preserved - keeps ...（列出该角色在哪些镜头出现、必须保持哪些特征）

detailed_description:
（一段整体风格描述）
[Shot 1] ...（画面描述，可加台词：<d>[Chinese] 台词</d>，带精确时间戳如 At 00:03.300）
[Shot 2] At 00:XX.XXX, ...（后续镜头，用 match on action / eyeline match 等转场词衔接）

overall_soundscape:
（环境音描述）

non_diegetic_music:
（配乐描述）

【规则】
1. 参考图编号 <Picture N> 从 1 开始，按用户提供的参考图顺序绑定；用户没提供足够参考图时，只写你确定有的角色。
2. 总时长控制在 {config.TOTAL_DURATION_MIN}-{config.TOTAL_DURATION_MAX} 秒，分 2-5 个 [Shot]。
3. 台词用 <d>[Chinese] ...</d> 包裹，环境音和配乐按需填写。
4. retention_analysis 是角色一致性关键，务必详细列出每个角色在哪些镜头、保持哪些外貌/服装特征。
5. 只输出剧本正文，不要输出任何额外解释。
"""


def _resolve_base_url() -> str:
    """返回 LLM base_url。

    若 config.LLM_BASE_URL 已显式配置则直接用它；
    否则自动通过 SSH 隧道把实例上的 LLM 端口映射到本机。
    """
    if config.LLM_BASE_URL:
        return config.LLM_BASE_URL
    import llm_tunnel
    return llm_tunnel.ensure_tunnel(
        remote_port=config.LLM_REMOTE_PORT,
        local_port=config.LLM_LOCAL_PORT,
    )


def _build_client():
    base_url = _resolve_base_url()
    return OpenAI(base_url=base_url, api_key=config.LLM_API_KEY, timeout=600)


def generate_script(theme: str, ref_image_count: int = 1) -> str:
    """输入创作主题，输出 Zealman 结构化剧本全文（字符串）。

    ref_image_count: 用户实际提供的天素罗参考图数量，用于 <Picture N> 绑定提示。
    """
    client = _build_client()

    user_msg = f"创作主题：{theme}\n\n用户提供了 {ref_image_count} 张{config.CHARACTER_NAME}参考图，请按顺序用 <Picture 1> 到 <Picture {ref_image_count}> 绑定。"

    resp = client.chat.completions.create(
        model=config.LLM_MODEL,
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_msg},
        ],
        temperature=0.8,
    )

    script = resp.choices[0].message.content.strip()
    return script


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

STORY_SYSTEM_PROMPT = f"""你是一位专业的 AI 视频剧本导演，专为 MiniMax H3（参考图生视频）工作流做故事拆段。

【任务】
用户会给你一个故事大纲（可能很简短，如"天素罗大冒险，最后打败魔王"）。
你需要把它智能地拆分成多个连续的段落（segment），每个段落对应一段可独立生成的视频。

【主角设定——必须严格遵守，这是全片成败关键】
主角：{config.CHARACTER_ANCHOR}

【角色一致性铁律——每一个段落的描述都要反复强调】
{config.CONSISTENCY_EMPHASIS}

【内容红线——必须遵守】
{config.CONTENT_REDLINE}

【拆段规则】
1. 段数由你根据故事复杂度智能决定，范围 {config.STORY_SEGMENT_MIN}-{config.STORY_SEGMENT_MAX} 段。简单故事少拆，复杂故事多拆。
2. 每段是一个相对完整的情节节拍（起承转合中的一环），段与段之间要有情节推进和衔接。
3. 每段时长 {config.STORY_SEGMENT_DURATION_MIN}-{config.STORY_SEGMENT_DURATION_MAX} 秒，总时长不超过 {config.STORY_TOTAL_DURATION_MAX} 秒。
4. 每段的 prompt 要写成一个完整的 Zealman H3 结构化剧本，包含以下段落（与单段模式格式一致）：
   subject_definitions / summary / retention_analysis / detailed_description / overall_soundscape / non_diegetic_music
5. 每段 prompt 里都要完整重申主角的反特征（不是鸡不是鸭、没有嘴/翅膀/尾巴/鼻子/手/脚趾），宁可重复啰嗦不可省略。

【输出格式——严格 JSON，不要输出任何额外文字或 markdown】
{{
  "story_title": "故事标题",
  "total_segments": 3,
  "segments": [
    {{
      "id": 1,
      "duration_sec": 6,
      "summary": "一句话概括这一段的情节（供用户快速审阅）",
      "prompt": "这一段完整的 Zealman H3 结构化剧本（含 subject_definitions/summary/retention_analysis/detailed_description/overall_soundscape/non_diegetic_music 六段）"
    }},
    {{
      "id": 2,
      "duration_sec": 8,
      "summary": "……",
      "prompt": "……"
    }}
  ]
}}

【注意】
- 只输出上述 JSON，不要输出 markdown 代码块标记、不要输出解释。
- segments 数组按故事时间顺序排列。
- prompt 字段里可以包含换行符（JSON 字符串用 \\n 表示）。
"""


def generate_story_segments(outline: str, ref_image_count: int = 1) -> dict:
    """输入故事大纲，让 LLM 智能拆分成 N 段，每段含 summary + 完整 prompt。

    返回 dict：
    {
      "story_title": str,
      "total_segments": int,
      "segments": [
        {"id": 1, "duration_sec": 6, "summary": "...", "prompt": "..."},
        ...
      ]
    }
    """
    client = _build_client()

    user_msg = (
        f"故事大纲：{outline}\n\n"
        f"用户提供了 {ref_image_count} 张{config.CHARACTER_NAME}参考图，"
        f"每段的 subject_definitions 里请按顺序用 <Picture 1> 到 <Picture {ref_image_count}> 绑定。\n\n"
        f"请把这个故事智能拆分成合适的段数，输出 JSON。"
    )

    resp = client.chat.completions.create(
        model=config.LLM_MODEL,
        messages=[
            {"role": "system", "content": STORY_SYSTEM_PROMPT},
            {"role": "user", "content": user_msg},
        ],
        temperature=0.8,
    )

    content = resp.choices[0].message.content.strip()
    return _parse_story_json(content)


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

    # 规范化：补 id、约束段数和时长
    total = len(segments)
    total = max(config.STORY_SEGMENT_MIN, min(config.STORY_SEGMENT_MAX, total))
    normalized = []
    for i, seg in enumerate(segments[:total], start=1):
        dur = int(seg.get("duration_sec") or 0)
        dur = max(config.STORY_SEGMENT_DURATION_MIN,
                  min(config.STORY_SEGMENT_DURATION_MAX, dur)) if dur else config.STORY_SEGMENT_DURATION_MIN
        normalized.append({
            "id": i,
            "duration_sec": dur,
            "summary": (seg.get("summary") or "").strip(),
            "prompt": (seg.get("prompt") or "").strip(),
        })

    return {
        "story_title": data.get("story_title") or "未命名故事",
        "total_segments": total,
        "segments": normalized,
    }


if __name__ == "__main__":
    s = generate_script("天素罗在草地上被一阵风吹得滚来滚去", ref_image_count=3)
    print(s)
