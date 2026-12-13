# -*- coding: utf-8 -*-
"""天素罗 AI 视频流水线 — 全局配置
所有外部密钥/地址一律从环境变量读取，不硬编码。
"""

import os

# ============ 加载 .env（本机私密配置，不硬编码、不入库）============
# 项目根目录的 .env 存放个人密钥（AutoDL token 等）。
# .env 已被 .gitignore 忽略，开源时只提供 .env.example 模板。
def _load_dotenv():
    env_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
    if not os.path.exists(env_path):
        return
    with open(env_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, val = line.partition("=")
            key = key.strip()
            val = val.strip()
            # 只设置尚未在环境中存在的变量（环境变量优先级更高）
            if key and val and key not in os.environ:
                os.environ[key] = val

_load_dotenv()

# ============ 路径配置 ============
# BASE_DIR 默认为项目所在目录（开源友好：解压到哪都能跑），
# 也可用环境变量 TSSL_BASE_DIR 覆盖到任意目录。
BASE_DIR = os.environ.get("TSSL_BASE_DIR") or os.path.dirname(os.path.abspath(__file__))
REFS_DIR = os.path.join(BASE_DIR, "refs")          # 天素罗参考图
OUTPUTS_DIR = os.path.join(BASE_DIR, "outputs")     # 生成的分镜片段
FINAL_DIR = os.path.join(BASE_DIR, "final")         # 拼接后的成片
WORKFLOW_DIR = os.path.join(BASE_DIR, "workflow")   # ComfyUI workflow 模板
LOGS_DIR = os.path.join(BASE_DIR, "logs")           # 运行日志
PROMPTS_DIR = os.path.join(BASE_DIR, "prompts")     # 分镜表 JSON 存档
CHARACTER_LIB_DIR = os.path.join(BASE_DIR, "角色仓库")  # 角色仓库（每角色一个子文件夹）
UPLOAD_DIR = os.path.join(BASE_DIR, "uploads")      # 用户临时上传的参考图/音频（生成时临时存放）

# 参考图槽位约束（对应工作流 ref_image_0~8，共 9 张）
REF_IMAGE_MAX = 9          # 总参考图上限（工作流硬限制）
ENV_IMAGE_MAX = 2          # 环境参考图上限（用户规则）
CHAR_IMAGE_MAX = 1         # 每个角色参考图上限（用户规则）

# ============ 角色设定（可配置，便于开源换角色）============
# 角色相关设定优先从「角色配置.json」读取；文件不存在时使用下方内置默认值。
# 开源/换角色时，只需修改 角色配置.json（或替换成自己的角色文件），
# 无需改动代码。角色锚点描述是所有镜头共用、一字不改的画风统一锚点。
def _load_character_config():
    import json as _json
    cfg_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "角色配置.json")
    if os.path.exists(cfg_path):
        try:
            with open(cfg_path, "r", encoding="utf-8") as _f:
                return _json.load(_f)
        except Exception:
            pass
    return {}

_CHAR_CFG = _load_character_config()

CHARACTER_NAME = _CHAR_CFG.get("角色名称", "天素罗")

CHARACTER_ANCHOR = _CHAR_CFG.get("角色锚点描述", (
    "一种极其独特的圆润可爱虚构生物，外形是一团蓬松柔软的黄色毛绒团子。"
    "【关键特征——必须严格遵守】它不是鸡、不是鸭、不是任何现实鸟类或家禽："
    "没有尖嘴、没有翅膀、没有尾巴、没有鼻子、没有手、没有脚趾，"
    "全身就是一个圆滚滚的黄色毛绒球体，表面是柔软蓬松的绒毛质感。"
    "头部有一小撮棕色刘海，一对大大的蓝色圆眼睛，表情呆萌温和。"
    "暴力美学风格，但绝不见血、无任何写实伤害，被打击时只会散落无害的黄色绒毛絮"
))

NEGATIVE_PROMPT = _CHAR_CFG.get("负面提示词", "文字,水印,logo,模糊,变形,多手多脚,血腥,写实伤口,真人,恐怖")

CONTENT_REDLINE = _CHAR_CFG.get("内容红线说明", (
    "虚构生物的暴力美学艺术表达：绝不见血、无任何写实伤害，被打击时只散落无害绒毛絮。"
))

CONSISTENCY_EMPHASIS = _CHAR_CFG.get("一致性强调", (
    "角色极其容易被 AI 误判成小鸡、小鸭、鸟等现实动物，必须在 "
    "subject_definitions、retention_analysis、detailed_description 三个段落里反复重申其反特征，宁可重复啰嗦不可省略。"
))

# ============ 编剧 LLM（开源模型，复用镜像内置 GGUF + llama.cpp）============
# 实际部署：镜像已预置 Qwen3-VL-8B-Instruct-abliterated GGUF 模型（无审查、非thinking，4.7G），
# llm_server.py 用 llama_cpp 加载，跑在实例 8001 端口，
# 通过 SSH 隧道（llm_tunnel.py）映射到本机 127.0.0.1:8001。
# 若不设 TSSL_LLM_BASE_URL，module1 会自动调用 llm_tunnel.ensure_tunnel() 建隧道。
LLM_BASE_URL = os.environ.get("TSSL_LLM_BASE_URL", "")   # 留空=自动走 SSH 隧道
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

# ============ 角色参考图（天素罗定妆图，支持多图）============
# 角色一致性核心：把多张定妆图（正面/侧面/背面/表情等）放到 refs/ 目录，
# 这里列出文件名，生成时全部作为参考图传给 H3，让模型从多角度理解角色。
# 文件名需与 refs/ 目录下的实际文件一致。
# 角色一致性核心：把定妆图放到 refs/ 目录，生成时全部作为参考图传给 H3。
# 文件名需与 refs/ 目录下的实际文件一致（module2 会自动列出）。
CHARACTER_REF_IMAGES = [
    "Image_1788520990047_508.jpg",   # 三视图（侧面/正面/背面）
]

# 生成模式：多图参考的用法（阶段 A 联调时根据你的 workflow 实测调整）
#   "ref_only"    ：只用多张参考图（参考图生视频）
#   "first_frame" ：首帧图 + 参考图（锁定起始画面）
#   "first_last"  ：首尾帧（两张图夹中间生成，精确控制起止）
GEN_MODE = "ref_only"

# ============ 生成参数 ============
SHOT_DURATION_MIN = 4   # 单镜头最短秒数
SHOT_DURATION_MAX = 10  # 单镜头最长秒数
TOTAL_DURATION_MIN = 15  # 成片最短
TOTAL_DURATION_MAX = 24  # 成片最长
RESOLUTION = "768p"      # H3 开源权重最高 768p

# ============ 故事模式（输入大纲 → LLM 拆段 → 分段生成 → 拼接）============
STORY_SEGMENT_MIN = 2        # 故事最少拆段数（LLM 决定段数，此为下限）
STORY_SEGMENT_MAX = 6        # 故事最多拆段数（防 LLM 拆出几十段烧钱）
STORY_SEGMENT_DURATION_MIN = 4   # 单段最短秒数（故事模式）
STORY_SEGMENT_DURATION_MAX = 10  # 单段最长秒数（故事模式）
STORY_TOTAL_DURATION_MAX = 48    # 故事成片总时长上限（秒），超出则提醒/截断

# 失败重试
MAX_RETRY = 3
RETRY_BACKOFF = [1, 2, 4]  # 指数退避秒数

# 轮询间隔
POLL_INTERVAL_SEC = 5
POLL_TIMEOUT_SEC = 1800  # 单任务最长等待 30 分钟


# ============ 实例池（算力解耦：多实例主备切换 + 多卡降级）============
# 核心思想：不把「创作」绑死在某一张卡/某个实例上。
# 开机时自动发现账号下所有实例，按优先级逐个尝试，谁有货就开谁，主力没货自动降级到备卡。
#
# 重要（开源友好）：默认「自动发现」账号下所有实例，**不硬编码任何实例 UUID**。
# 其他使用者只需在 .env 里填 TSSL_AUTODL_TOKEN，即可自动适配各自的实例。
#
# 可选：若想手动指定实例池（例如只固定用某几个实例、或自定义优先级顺序），
# 用环境变量 TSSL_INSTANCE_POOL 覆盖（JSON 数组字符串），每项字段：
#   uuid       实例 UUID（在 AutoDL 控制台或 list_instances 里看，pro- 开头）
#   gpu_spec    算力规格 ID（见 autodl.art 文档附录：5090-p / v-48g / h800 ...，可选）
#   region      地区说明（仅注释用，可选）
#   priority    优先级：0=主力（最先尝试），数字越大越靠后（降级备卡）
#
# 优先级规则（自动发现时）：
#   1. 已在 running 的实例排最前（复用，不额外扣开机动作）
#   2. 其余按创建时间排序（最早创建的当主力）
# 若设了 TSSL_INSTANCE_POOL，则完全按该列表的 priority 顺序，忽略自动发现。
INSTANCE_POOL = None  # 由 autodl_control._get_pool() 决定：优先读环境变量，否则自动发现

# 实例池是否启用（True=按优先级主备切换+降级，False=退回单实例逻辑）
INSTANCE_POOL_ENABLED = os.environ.get("TSSL_INSTANCE_POOL_ENABLED", "1") == "1"


def ensure_dirs():
    """确保所有目录存在。"""
    for d in (REFS_DIR, OUTPUTS_DIR, FINAL_DIR, WORKFLOW_DIR, LOGS_DIR, PROMPTS_DIR,
              CHARACTER_LIB_DIR, UPLOAD_DIR):
        os.makedirs(d, exist_ok=True)
