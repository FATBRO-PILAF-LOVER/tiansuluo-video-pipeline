# 天素罗 AI 视频流水线 — 使用说明

本地工作台支持原文直接生成、Qwen 编剧后审阅生成，以及故事分段和本地拼接。视频由 AutoDL 上的 ComfyUI / MiniMax H3 生成。

当前候选版为 **v2.0.0-rc.1**。旧版调用方请先阅读[更新记录和迁移说明](CHANGELOG.md)，特别是关机接口的目标实例参数。候选版已通过本地验证，仍待真实云端联调。

## 快速开始

```bash
# 1. 安装依赖
pip install -r requirements.txt

# 2. 配置密钥：复制模板为 .env 并填入你的 AutoDL Token
cp .env.example .env   # 然后编辑 .env，填 TSSL_AUTODL_TOKEN

# 3. 启动后端
python -m uvicorn server:app --host 127.0.0.1 --port 8000

# 4. 浏览器打开前端
# http://127.0.0.1:8000/
```

## 项目结构

```
E:\天素罗\视频流水线\
├── server.py             # Web 后端（FastAPI）：接口 + 看门狗自动关机
├── static/index.html     # 前端页面（开关机开关 + 心跳 + 进度）
├── config.py             # 全局配置（密钥走 .env，不硬编码）
├── 角色配置.json          # 角色设定（换角色/开源只需改这里）
├── autodl_control.py     # AutoDL 实例控制（开关机/查地址）
├── module1_编剧.py        # LLM 生成 Zealman 结构化剧本
├── module2_提示词转换.py   # 剧本 + 参考图 打包
├── module3_生成.py        # ComfyUI 提交/轮询/下载
├── llm_server.py         # 实例端 LLM 服务（Qwen3-VL-8B-Instruct-abliterated，OpenAI 兼容）
├── llm_tunnel.py         # SSH 隧道：实例 LLM 端口 → 本机 localhost
├── deploy_llm.py         # 一键在实例上部署/启动 LLM 服务（幂等）
├── main.py               # 命令行入口（非 Web 模式）
├── .env                  # 私密配置（token，已被 gitignore）
├── .env.example          # 配置模板（开源分享用）
├── refs/                 # 角色参考图（定妆图）
├── outputs/              # 生成的成片
├── workflow/             # ComfyUI workflow 模板 JSON
└── logs/                 # 日志
```

## 使用工作台

使用项目虚拟环境和单个 FastAPI 进程，浏览器访问 http://127.0.0.1:8000/ 。直接打开 HTML 文件无法调用本地接口。

- **按原文生成** 直接提交输入文本，无需编剧服务。默认 9:16、15 秒，支持选择画幅和 1–24 秒。节点未公布所选画幅时中止提交。实际支持的秒数、尺寸以目标节点和下载文件为准。
- **LLM 优化提示词** 需要已运行的实例或外部编剧服务，支持 15–24 秒。可编辑剧本后选择「按此剧本生成」。故事拆为 2–6 段，每段 4–10 秒，合计不超过 48 秒。每段保留原片，拼接沿用第一段尺寸，缺少音轨的分段补静音。
- **参考图** 仅发送本次选择的图片。按选入顺序编号，最多 9 张，其中环境图最多 2 张。编剧接收图号、类别和用户文字，需在文字中说明本体、卵等具体关系。命令行 main.py 默认使用 refs/。参考音频暂未接入。
- **原片** 工作台在内存里移除 RTX 超分节点并重连输入，保留原始模板。手动调试模板可在 inject_prompt 的 item 里指定 use_rtx=True，该路径仍可能因显卡支持问题失败。

## 费用与恢复

开机和提交生成可能启动收费算力。仅明确无库存时尝试下一台。开机结果未知时先在 AutoDL 控制台核对。已有在线实例只复用，手动关闭时核对目标 UUID。

页面每 15 秒发送心跳。失联超过 60 秒且没有活动任务、没有待取回或提交不明的任务、远端队列确认空闲时，看门狗只尝试关闭本进程发起并确认开机的实例。手动关机也会检查任务和队列。发出关机请求后需确认最终状态。服务退出后看门狗不再运行，重启后不会继承自动关机权限。

每次提交在本机 logs/job_*.json 保存剧本、参考图文件名、实例编号和任务进度，请按私人素材保管。浏览器在同一站点记住三个任务编号。查询断线可重新查询，轮询或下载超时用「继续原任务」按原实例与 prompt_id 取回。故事模式会继续生成原计划中尚未提交的分段。若提交结果未知且没有 prompt_id，请先核对远端历史与队列，确认已保存结果再解除关机保护。恢复期间与保护生效期间，运行中的实例仍可能计费。

## 配置说明

所有密钥在 `.env`（不入库）：

| 变量 | 说明 |
|---|---|
| `TSSL_AUTODL_TOKEN` | AutoDL 开发者 Token（控制台 → 账号 → 设置 → 开发者Token） |
| `TSSL_AUTODL_INSTANCE_UUID` | 实例 UUID（可选，不填则自动发现账号下所有实例） |
| `TSSL_INSTANCE_POOL` | 实例池（可选，手动指定实例顺序/优先级，默认自动发现） |
| `TSSL_LLM_BASE_URL` | 本地开源 LLM 的 OpenAI 兼容地址 |
| `TSSL_LLM_MODEL` | LLM 模型名 |

### 实例池

优先使用显式 TSSL_INSTANCE_POOL，其次为 TSSL_AUTODL_INSTANCE_UUID。两者都留空时默认自动发现账号内实例，优先复用已经运行且 ComfyUI 检查通过的服务。若账号有其他用途的实例，建议明确指定池范围。关闭实例池后需要设置单实例 UUID。

## 编剧 LLM 部署（复用镜像内置 GGUF + llama.cpp）

编剧 LLM **无需重新下载模型**——「MINIMAX-H3提速500高画质」镜像已预置
`Qwen3-VL-8B-Instruct-abliterated` GGUF 模型（无审查、非 thinking 型，4.7G），
通过 llama_cpp 加载，SSH 隧道映射到本机。**前提：实例已开机（running）**。

```bash
# 一键部署（幂等）：传 llm_server.py → 启动服务 → 验证就绪
.venv/Scripts/python.exe deploy_llm.py
```

部署完成后，`module1_编剧.py` 调用时会**自动建立 SSH 隧道**（`llm_tunnel.py`）
把实例的 8001 端口映射到本机 `127.0.0.1:8001`，无需手动操作。

> 注意：
> - AutoDL 应用实例只固定转发 6006(ComfyUI)/6008(控制面板)，
>   自定义端口（LLM 的 8001）必须走 SSH 隧道才能被本机访问。
> - 后台启动 LLM 服务必须用「独立 tssl_start_llm.sh + nohup」方式，
>   paramiko `exec_command` 直接 `nohup ... &` 的进程会随会话关闭被清理。

## 开源注意事项

- **密钥绝不入库**：所有 token/API key 走 `.env`，`.gitignore` 已忽略。
- **角色可配置**：`角色配置.json` 里改角色名/锚点描述/红线说明，即可换成其他角色，无需改代码。
- **参考图是业务数据**：`refs/` 目录已 gitignore，开源时需用户自己准备。
- 分享时只提供 `.env.example`（模板），不含真实 token。
