# 天素罗视频工作台

**v2.0.0-rc.3** · 本机运行的单用户视频工作台。输入一句创意，选角色，做一条视频，或者把同一故事拆成多段再合成 MP4。可先看分镜，也可一键成片。

| 你想做什么 | 最少需要什么 |
| --- | --- |
| 创建角色、查看角色描述如何进入提示词 | 本机工作台 |
| 写剧本、预览分镜 | 本机 Qwen 或兼容 OpenAI 的编剧接口 |
| 按原文生成单片 | 可用的 ComfyUI 视频工作流 |
| 从主题生成连续视频 | 编剧 + 视频工作流，拼接在本机完成 |
| 回看、下载、替换配乐 | 本机已取回的文件 |

## 1　启动工作台

需要 Python 3.10 及以上版本。推荐 64 位 Python 3.13。Windows 下将源码完整解压到可写目录，**双击 [start.bat](start.bat)**。首次会在项目里建立 `.venv` 并联网安装 Python 依赖。启动后访问 [本机工作台](http://127.0.0.1:8000/)，保留终端窗口。直接打开 HTML 会显示启动指引。

首次安装后想先跑自检，可以在项目根目录执行 `.\start.bat --check`。该命令也能自动创建虚拟环境和安装依赖，自检完成后会退出。

也可以在项目根目录手动安装。已有环境升级时请先装新版依赖。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe doctor.py
.\.venv\Scripts\python.exe start.py
```

Linux / macOS 可使用下列命令。本文命令在 Windows 上实测，其他平台需自行准备兼容的编剧引擎或接口。

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python doctor.py
python start.py --no-browser
```

下文的 `python` 指项目虚拟环境的解释器。端口被占用时可用 `python start.py --port 8010`。工作台只监听本机，内含可操作收费资源的接口。请使用单个服务进程，避免热重载、多进程和直接暴露到公网。远程使用时，通过自己的认证和安全隧道访问回环端口。

**第一次体验**可以不填任何密钥。打开「角色仓库」，创建一个角色，填写外形、材质和动作限制，选「仅用文字」或加一张参考图。点击「使用这个角色」，输入主题，再点「查看实际描述」。新安装的仓库是空的，示例角色规则在 [角色配置.json](角色配置.json)，个人图片需自己提供。

## 2　选择编剧

首次配置时复制 [.env.example](.env.example) 为 `.env`，保留已有个人配置。每行填一项，不加引号或行尾注释。系统环境变量优先。修改后重启工作台。

**推荐本机编剧**。Windows x64 运行以下命令安装约 2.5 GB 的量化模型和 CPU 引擎。下载来自 [Qwen3-4B-Instruct-2507 GGUF](https://huggingface.co/unsloth/Qwen3-4B-Instruct-2507-GGUF) 的 ModelScope 镜像或 Hugging Face，以及 [llama.cpp b13418](https://github.com/ggml-org/llama.cpp/releases/tag/b13418)。脚本校验 SHA-256，下载中断后可以重新运行。

```powershell
.\.venv\Scripts\python.exe setup_writer.py --engine cpu
# 有合适的显卡和驱动时可额外安装 Vulkan 引擎，复用同一份模型
.\.venv\Scripts\python.exe setup_writer.py --engine vulkan --engine-only
```

设置 `TSSL_WRITER=local` 即可锁定本机编剧。自动引擎模式先试 Vulkan，启动失败且已装 CPU 版时会退回 CPU。每轮编剧按需加载并在完成后退出，首次需要等待。非 Windows 系统可通过 `TSSL_WRITER_BIN` 和 `TSSL_WRITER_GGUF` 指向带相同命令参数的 llama-server 和模型，或直接接入独立接口。

**已有编剧接口**可填写以下三项，在需要鉴权时再填 `TSSL_LLM_API_KEY`。地址应为服务的 API 根地址，程序会追加 `/chat/completions`。提供方可能收取费用。编剧获得主题、角色文字、图号和时长要求，参考图片在生成视频时交给视频服务。

```dotenv
TSSL_WRITER=external
TSSL_LLM_BASE_URL=http://127.0.0.1:8080/v1
TSSL_LLM_MODEL=your-model-name
```

`TSSL_WRITER=auto` 按独立接口、本地引擎、AutoDL 实例内编剧的顺序选择已配置方案。请求发出后不会因超时自动转投其他接口。旧版实例内编剧依赖特定镜像和 SSH，见[工作流与接入说明](docs/workflows.md)。如果已有视频后端、暂时没有编剧，单片可勾选「直接用原文」。

## 3　连接视频服务

选下面的一条路径。安装本项目不会自动下载视频权重、创建云主机或创建 AutoDL 实例。

**自管 ComfyUI** 可用内置 Wan 2.2 5B 方案。按 [ComfyUI 官方文档](https://docs.comfy.org/tutorials/video/wan/wan2_2) 准备对应模型并先在 ComfyUI 里确认能出片。可用自己的 H3 服务或自定义工作流替代。直连优先于 AutoDL，工作台不负责直连服务的开关机。

```dotenv
TSSL_COMFYUI_URL=http://127.0.0.1:8188
TSSL_WORKFLOW=wan22
```

**AutoDL 应用实例**推荐指定一台已配置 H3 的应用实例。填写下列空值。默认开机单价上限为每小时 4 元，可调整。只有实例池和单机编号都留空时，才按应用名精确匹配。详见[应用实例 API](https://autodl.art/docs/app_api/) 与[工作流配置](docs/workflows.md)。

```dotenv
TSSL_WORKFLOW=h3
TSSL_AUTODL_TOKEN=
TSSL_AUTODL_INSTANCE_UUID=
TSSL_MAX_HOURLY_YUAN=4
```

先运行 `python doctor.py`，检查文件、依赖和实际 FFmpeg 编解码。加 `--online` 可查询已配置实例或直连服务，不开关机、不提交视频。实例都关闭时会跳过远端节点检查。算力详情可按需查余额和单价。单价上限约束新开机，**总费用**还取决于实际运行时间、存储等项目，以平台账单为准。

## 4　生成与取回

1. **单条视频**。输入画面描述，选择角色和场景。点「优化提示词」可编辑剧本，也可按原文直接生成。
2. **连续故事**。推荐先用 4 段 × 5 秒，选择自动衔接。点「先看分镜」检查每一段，或点「一键成片」。允许 2–6 段，每段 4–10 秒，计划总长最多 48 秒。模型按帧数取整，成片长度可能略有差异。
3. **预览与重拍**。每段生成后会先下载到本机。打开「作品记录」可看完整成片和每段原片。展开第 N 段选择重拍，会复用核验过的前 N−1 段，从第 N 段继续，保留旧版。
4. **配乐**。点「更换配乐」选择 WAV、MP3、FLAC 或 M4A 文件，单个最大 32 MB。新版本替换完整音轨，保留画面和原声版。此功能在本地执行，不涉及云端音色或参考音频生成。

### 中断与费用

- 生成前需确认算力使用。建议勾选「完成后关闭本工作台启动的实例」。复用外部已运行实例时，请在服务方自行管理关机。
- 关闭网页后，后台服务能继续工作。关掉启动窗口、电脑睡眠或网络中断会影响轮询、下载和自动关机。云端运行可能继续计费。请保持本机运行并查看任务末尾的关机状态。
- 收到超时或提交结果不明提示时，打开原任务，点「核对并续接任务」。已有远端任务号时继续取回，提交结果不明时只按客户端编号查队列和历史。若成功取回，会继续执行本次原计划里剩余的段落。避免重新点击生成。
- 只有确认未尝试过视频提交的启动失败，才会出现「用原分镜重连」。此操作可能再次开机。解除关机保护前请核对远端任务和文件。服务重启后不会自行认领上次启动的机器。
- 生成期间、队列状态未知、存在未解除保护的暂停任务时会阻止普通关机。空闲看门狗会在页面约一分钟没有心跳后检查工作台归属及远端队列。

## 数据、排错与验证

`角色仓库/` 存描述和角色图，`uploads/` 存临时参考图，`prompts/` 存草稿，`logs/` 存恢复记录，`outputs/` 存原片，`final/` 存成片及配乐版。可用 `TSSL_BASE_DIR` 指定独立数据目录。记录含本机路径，升级时保留目录和盘符。模型在源码下的 `.local/writer/`。请备份个人文件，密钥、这些运行数据和模型均不随源码分发。

- [工作流、模型和自定义映射](docs/workflows.md)
- [命令行、接口、排错和验收](docs/verification.md)
- [迁移与版本记录](CHANGELOG.md)

本候选版已在 Windows 上实际完成 H3 单片、四段故事、保留前三段重拍结尾和本机拼接。Wan 2.2 和自定义模板通过离线验证，未确认在你的机器上能运行对应权重。仓库代码、第三方依赖、模型权重、服务及个人素材分别适用各自的许可和使用条件。
