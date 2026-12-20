# -*- coding: utf-8 -*-
"""天素罗 AI 视频流水线 — 全局配置
所有外部密钥/地址一律从环境变量读取，不硬编码。
"""

import os

import story_timing

# ============ 加载 .env（本机私密配置，不硬编码、不入库）============
# 项目根目录的 .env 存放个人密钥（AutoDL token 等）。
# .env 已被 .gitignore 忽略，开源时只提供 .env.example 模板。
ENV_FILE = os.getenv("TSSL_ENV_FILE", os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"))
HOSTED_ENV_KEYS = frozenset(k for k in os.environ if k.startswith("TSSL_HOSTED_"))


def read_dotenv(env_path):
    values = {}
    with open(env_path, "r", encoding="utf-8-sig") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, val = line.partition("=")
            key = key.strip()
            val = val.strip()
            if key.startswith("TSSL_") and val:
                values.setdefault(key, val)
    return values


def _load_dotenv():
    if os.path.exists(ENV_FILE):
        for key, val in read_dotenv(ENV_FILE).items():
            os.environ.setdefault(key, val)

_load_dotenv()

# ============ 路径配置 ============
# BASE_DIR 默认为项目所在目录（开源友好：解压到哪都能跑），
# 也可用环境变量 TSSL_BASE_DIR 覆盖到任意目录。
PROJECT_DIR = os.path.dirname(os.path.abspath(__file__))
BASE_DIR = os.path.abspath(os.environ.get("TSSL_BASE_DIR") or PROJECT_DIR)
REFS_DIR = os.path.join(BASE_DIR, "refs")          # 天素罗参考图
OUTPUTS_DIR = os.path.join(BASE_DIR, "outputs")     # 生成的分镜片段
FINAL_DIR = os.path.join(BASE_DIR, "final")         # 拼接后的成片
WORKFLOW_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "workflow")   # ComfyUI workflow 模板
LOGS_DIR = os.path.join(BASE_DIR, "logs")           # 运行日志
PROMPTS_DIR = os.path.join(BASE_DIR, "prompts")     # 分镜表 JSON 存档
CHARACTER_LIB_DIR = os.path.join(BASE_DIR, "角色仓库")  # 角色仓库（每角色一个子文件夹）
UPLOAD_DIR = os.path.join(BASE_DIR, "uploads")      # 用户临时上传的参考图/音频（生成时临时存放）

# 参考图槽位约束（对应工作流 ref_image_0~8，共 9 张）
REF_IMAGE_MAX = 9          # 总参考图上限（工作流硬限制）
ENV_IMAGE_MAX = 2          # 环境参考图上限（用户规则）
CHAR_IMAGE_MAX = 1         # 每个角色参考图上限（用户规则）

# ============ 角色设定（可配置，便于开源换角色）============
def _load_character_config():
    import json
    path = os.environ.get("TSSL_CHARACTER_CONFIG") or os.path.join(PROJECT_DIR, "角色配置.json")
    keys = ("角色名称", "角色锚点描述", "负面提示词", "内容红线说明", "一致性强调")
    try:
        with open(path, encoding="utf-8-sig") as f:
            data = json.load(f)
        if not isinstance(data, dict) or any(not isinstance(data.get(k), str)
                                             or not data[k].strip() for k in keys):
            raise ValueError("缺少有效的角色字段")
        return data
    except (ValueError, OSError) as exc:
        raise RuntimeError(f"请检查角色配置文件 {path}，{exc}") from exc


_CHAR_CFG = _load_character_config()
CHARACTER_NAME = _CHAR_CFG["角色名称"]
CHARACTER_ANCHOR = _CHAR_CFG["角色锚点描述"]
NEGATIVE_PROMPT = _CHAR_CFG["负面提示词"]
CONTENT_REDLINE = _CHAR_CFG["内容红线说明"]
CONSISTENCY_EMPHASIS = _CHAR_CFG["一致性强调"]
ACTION_GUIDE = _CHAR_CFG.get("动作要求", "")
ACTION_REPLACEMENTS = _CHAR_CFG.get("编剧动作替换", {})

# ============ 编剧（独立接口、本地 llama.cpp 或已启动的实例）============
LLM_BASE_URL = os.environ.get("TSSL_LLM_BASE_URL", "")   # auto 模式优先显式接口，其次本机，再尝试已有实例
LLM_API_KEY = os.environ.get("TSSL_LLM_API_KEY", "EMPTY")   # 本地部署无需真 key
LLM_MODEL = os.environ.get("TSSL_LLM_MODEL", "Qwen3-VL-8B-Instruct-abliterated")

# LLM 服务在实例上的端口 / 本机映射端口（llm_tunnel 使用）
LLM_REMOTE_PORT = int(os.environ.get("TSSL_LLM_REMOTE_PORT", "8001"))
LLM_LOCAL_PORT = int(os.environ.get("TSSL_LLM_LOCAL_PORT", "8001"))

# ============ ComfyUI（AutoDL 部署的 H3 生成服务）============
# 留空 = 运行时通过 AutoDL API 动态获取最新 6006 地址（推荐，实例重启地址会变）。
# 也可用环境变量 TSSL_COMFYUI_URL 固定指定一个地址（调试用）。
COMFYUI_BASE_URL = os.environ.get("TSSL_COMFYUI_URL", "")
# 如果 AutoDL 服务需要鉴权（部分需要），填这里
COMFYUI_TOKEN = os.environ.get("TSSL_COMFYUI_TOKEN", "")

# ============ 生成参数 ============
SHOT_DURATION_MIN = 4   # 单镜头最短秒数
SHOT_DURATION_MAX = 10  # 单镜头最长秒数
TOTAL_DURATION_MIN = 6   # 未指定时的默认单片时长
TOTAL_DURATION_MAX = int(os.getenv('TSSL_MAX_CLIP_SECONDS', '24'))  # 单片上限由工作流决定
RESOLUTION = "768p"      # H3 开源权重最高 768p

# ============ 故事模式（输入大纲 → LLM 拆段 → 分段生成 → 拼接）============
STORY_SEGMENT_MIN = 2        # 故事最少拆段数（LLM 决定段数，此为下限）
STORY_SEGMENT_MAX = 6        # 故事最多拆段数（防 LLM 拆出几十段烧钱）
STORY_SEGMENT_DURATION_MIN = 4   # 单段最短秒数（故事模式）
STORY_TOTAL_DURATION_MAX = story_timing.DEFAULT_LIMIT  # 保留原有默认上限
STORY_SEGMENT_DURATION_MAX = min(TOTAL_DURATION_MAX, STORY_TOTAL_DURATION_MAX)  # 延长总时长时保持单段上限

# 轮询间隔
POLL_INTERVAL_SEC = 5
POLL_TIMEOUT_SEC = 1800  # 单任务最长等待 30 分钟


# ============ 实例池 ============
# 选择优先级为显式池、指定单机、自动发现。只在明确缺货时换卡。
# 实例池是否启用（True=按优先级主备切换+降级，False=退回单实例逻辑）
INSTANCE_POOL_ENABLED = os.environ.get("TSSL_INSTANCE_POOL_ENABLED", "1") == "1"


def ensure_dirs():
    """确保所有目录存在。"""
    for d in (REFS_DIR, OUTPUTS_DIR, FINAL_DIR, LOGS_DIR, PROMPTS_DIR,
              CHARACTER_LIB_DIR, UPLOAD_DIR):
        os.makedirs(d, exist_ok=True)
