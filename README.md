# 天素罗 AI 视频流水线 — 使用说明

一个「输入主题 → 自动出成片」的 AI 视频生成流水线，后端自动串联：
**AutoDL 开关机 → LLM 编剧 → 上传参考图 → ComfyUI(MiniMax H3) 生成 → 下载成片**，
前端是一个本地网页，含开关机开关、进度展示、退出自动关机保护。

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
├── llm_server.py         # 实例端 LLM 服务（Qwen2.5-7B，OpenAI 兼容）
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

## 前端交互设计（对应你的需求）

| 需求 | 实现 |
|---|---|
| 开关机显式开关 | 页面"开机/关机"按钮，实时显示状态 |
| 命令生成时自动开机 | 点"开始生成"→ 后端自动 `power_on` 并等待就绪 |
| 跑完不马上关机 | 生成完成后不调 `power_off`，保持开机 |
| 手动关机 | "关机"按钮 → `power_off` |
| **退出页面自动关机** | 前端每 15s 心跳，后端看门狗 60s 无心跳自动关机 |

## 配置说明

所有密钥在 `.env`（不入库）：

| 变量 | 说明 |
|---|---|
| `TSSL_AUTODL_TOKEN` | AutoDL 开发者 Token（控制台 → 账号 → 设置 → 开发者Token） |
| `TSSL_AUTODL_INSTANCE_UUID` | 实例 UUID（可选，不填则自动发现账号下所有实例） |
| `TSSL_INSTANCE_POOL` | 实例池（可选，手动指定实例顺序/优先级，默认自动发现） |
| `TSSL_LLM_BASE_URL` | 本地开源 LLM 的 OpenAI 兼容地址 |
| `TSSL_LLM_MODEL` | LLM 模型名 |

### 实例池（算力解耦，开源友好）

**默认零配置**：只填 `TSSL_AUTODL_TOKEN`，程序会自动调用 AutoDL API
`list_instances` 拉取你账号下的**所有**应用实例，自动排优先级：
- 已在 running 的实例排最前（优先复用，不额外触发开机）
- 其余按创建时间排序（最早创建的当主力）

开机/生成时逐个尝试，**谁有货就开谁**，主力没货自动降级到备卡。
**没有任何硬编码的实例 UUID**，所以别人 clone 下来、用自己的 AutoDL 账号，
也能直接适配各自的实例，无需改代码。

如需手动固定顺序，设 `TSSL_INSTANCE_POOL`（JSON 数组，见 `.env.example`）。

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
> - 后台启动 LLM 服务必须用「独立 start_llm.sh + nohup」方式，
>   paramiko `exec_command` 直接 `nohup ... &` 的进程会随会话关闭被清理。

## 开源注意事项

- **密钥绝不入库**：所有 token/API key 走 `.env`，`.gitignore` 已忽略。
- **角色可配置**：`角色配置.json` 里改角色名/锚点描述/红线说明，即可换成其他角色，无需改代码。
- **参考图是业务数据**：`refs/` 目录已 gitignore，开源时需用户自己准备。
- 分享时只提供 `.env.example`（模板），不含真实 token。
