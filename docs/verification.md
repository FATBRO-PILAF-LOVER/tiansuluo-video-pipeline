# 验收、命令行与故障处理

## 安装后先验证

在项目虚拟环境中执行。测试使用临时数据目录、模拟编剧和 ComfyUI 请求以及真实 FFmpeg，覆盖角色绑定、分段、重拍、声音替换、断线恢复、开关机保护和工作流映射。测试代码在导入应用之前屏蔽用户的 TSSL 环境变量和私有配置。请在单独的测试进程中运行。

```bash
python doctor.py
python -m pip install -r requirements-dev.txt
python -m unittest discover -s tests -t . -v
```

`doctor.py` 会实际编码、解码、取尾帧和拼接一秒钟的本地测试片，临时文件自动清理。工作台优先使用 PATH 中的 FFmpeg，找不到时使用 imageio-ffmpeg 附带的可执行文件。若系统版缺少 libx264 或 AAC，请安装带相应编码器的版本。Python 不需要另装 ffprobe。前端为静态文件，无须安装 Node.js。开发时可额外运行 `node --check static/studio.js`。

另可在 Windows 上用已安装的 Edge 检查工作台界面。每次使用临时浏览器配置和隔离的本机测试目录。测试会阻止真实生成请求，模拟首次预览返回 HTTP 502，核对重试前后的主题与角色资料。可用 `--browser` 指向其他 Chromium 浏览器。`--playback` 需要浏览器支持 H.264，使用本机临时生成的双色短片检查成片跳转和原片切换。

```bash
python -m tests.ui_smoke --preview-dir .local/smoke --playback
```

## 命令行

先启动工作台。命令行使用相同的本机服务、角色资料、工作流和任务队列。命令行的默认动作只生成本地提示词预览。下面示例需要先创建名为「小圆」的角色。如果仓库里有多张图，用 `--image 文件名.png` 指定一张。

```bash
python main.py "小圆跟着萤火虫回家" --character 小圆
python main.py "小圆跟着萤火虫回家" --character 小圆 --story 4 --seconds 5 --write-only
```

`--write-only` 会请求配置的编剧。兼容接口可能按量收费，实例内编剧要求实例已运行。命令行等待草稿时中断，仍可用 `python main.py --draft 编号` 查结果。

**下面的命令会提交视频，可能启动收费资源。** 生成请求将返回编号，可在网页的作品记录中打开。命令行默认请求完成后关闭本工作台确认启动的实例。直连服务或借用的实例需自行管理。

```bash
python main.py "小圆歪头看蝴蝶" --character 小圆 --seconds 6 --generate --raw
python main.py "小圆跟着萤火虫回家" --character 小圆 --story 4 --seconds 5 --generate
```

- `python main.py --job 编号` 只读查询。需要恢复时，在后面加 `--resume`。这会尝试找回原任务，可能继续提交原计划中尚未执行的分段。
- `--request-id` 可提供预先保存的 32 位小写十六进制编号，例如用 Python 的 `uuid.uuid4().hex` 生成。提交被中断时，先查该编号。相同编号及内容返回原任务，编号相同但内容不同返回 HTTP 409。
- `--port 8010` 可指定工作台的本机端口。工作流由服务端配置，不接受命令行用户传入的任意工作流路径。

## HTTP 接口

运行后的 [OpenAPI 页面](http://127.0.0.1:8000/docs) 列出请求模型。接口仅用于可信本机程序，不提供多用户隔离。终端、日志和完整任务详情可能含本机目录和剧本，请勿公开粘贴。

| 目的 | 请求 |
| --- | --- |
| 查功能与角色 | `GET /api/capabilities`，`GET /api/characters` |
| 本机编剧安装 | `GET /api/writer/setup` 查询状态，`POST` 同地址，JSON 字段 `action` 填 `install` 或 `pause`。首次安装会联网下载约 2.52 GB |
| 预览角色绑定 | `POST /api/prompt/preview`，传入 theme、ref_images 等 |
| 异步编剧 | `POST /api/drafts/{id}`，mode 填 single 或 story，随后 `GET` 同地址 |
| 提交单片 | `POST /api/generate`，传 theme、duration_sec 等。script 非空时直接使用 |
| 提交连续故事 | `POST /api/story/generate`，传 outline、count、seconds、auto_plan=true、transition=auto，或查阅后按 segments 提交 |
| 查作品与进度 | `GET /api/jobs`，`GET /api/generate/{id}`。已完成的连续成片含 `chapter_starts`，单位为秒。分段计时缺失或帧数不匹配时返回空数组 |
| 查原提交并续接 | `POST /api/generate/{id}/resume`。不会重发未能确认的分段 |
| 取成片、原片、配乐版 | `GET /api/video/{id}`，分段追加 `?index=0`，配乐版追加 `?edition=版本号` |
| 另存本地配乐 | `POST /api/generate/{id}/soundtrack`，multipart 字段 file |
| 查实例、价格 | `GET /api/instance/status`，`GET /api/instance/prices` |

`ref_images` 按选择顺序填写。示例中第一项是仓库中的文字角色，第二项使用角色文件夹内已有的图片，第三项使用上传接口返回的场景文件名。实际图号依次为空、1、2。

```json
[
  {"kind":"char","folder":"小圆"},
  {"kind":"char","folder":"小蓝","image":"pose.png"},
  {"kind":"env","image":"scene.png"}
]
```

使用预览稿时，请连同返回的 `cast_id` 一起提交原始选角。服务会比对角色名、描述与图片内容摘要。如需从第 4 段重拍，先取得原任务的完整分镜，只改第 4 段，使用新请求号，设置 `source_job_id` 为原任务编号，`reuse_count=3` 和 `auto_plan=false`。不得更改要沿用的段落、原角色资料或画幅。

## 排查

| 现象 | 建议 |
| --- | --- |
| 直接打开 HTML 看不到工作台 | 双击 start.bat 或执行 python start.py，使用 HTTP 地址 |
| 未接入算力 | 检查 .env 文件名、服务地址或实例编号，改后重启 |
| 角色资料变化导致拒绝提交 | 重新选角、检查是否替换了同名图片，再编剧 |
| 编剧未就绪或返回 502 | 检查模型、接口根地址、鉴权、本机可用内存和启动窗口。可试 CPU 模式。实例内预览需要先有运行中的实例 |
| 本机编剧下载中断 | 重新打开「编剧设置」继续安装。保留 .local/writer 下的 .part 文件。校验失败的下载会单独隔离 |
| 实例显示运行但服务不可用 | 查看 6006 上的 ComfyUI 启动日志、节点及模型。先执行 doctor.py --online，避免反复开机 |
| 提交结果未知、轮询超时 | 保留本机日志和原实例，在作品记录中核对并续接。找不到唯一匹配时会保持暂停 |
| 已取回全部分段但合成失败 | 核对磁盘空间和 FFmpeg，恢复原任务只需要本地合成 |
| 服务重启后仍有计费或关机待核对 | 到 AutoDL 确认实例与队列。关机回执丢失后仅查询状态，重启工作台也不会认领之前运行的实例 |

## 本候选版的验证边界

- 在 Windows 上，真实 Qwen 本地引擎、指向本机模型的兼容接口和配套实例内编剧均通过请求验证。第三方收费模型的响应格式和质量需要另测。
- 已验证 H3 单片及保留原片重拍。此前的四段重拍版为 486 帧、20.25 秒，第四段从第三段实际尾帧衔接。配乐替换在本机完成。
- 本轮通过配套 H3 服务完成三段和四段故事。三段为 124 + 119 + 119 帧，24 fps，15.08 秒。四段由隔离的 Edge 页面选角、输入主题并确认生成，测试转发器将表单交给实际后端，接着由本机 Qwen 拆分并生成四个远端任务。三个衔接点均采用运动上下文。成片为 124 + 119 + 119 + 119 帧，24 fps，20.04 秒。无页面心跳期间生成未中断，取回后确认关机。
- 在同一台 Windows 电脑上的独立目录测试首次启动，未使用个人 .env。使用预置的模型断点文件，经页面触发后下载完整的 CPU 引擎和模型最后 8 MiB，完成全文件校验及真实本机推理。其他操作系统和不同硬件需另验。
- Wan 2.2 5B 用上一段实际尾帧完成一条 121 帧、5.04 秒的对照片。测试主动丢弃成功的提交响应并模拟首次轮询超时。程序从队列找回原编号，随后通过续接接口完成取回，只有一次视频提交。原片无声，成片补静音。此样例出现角色和物体混合，不足以评判不同模型的普遍效果。
- 实测样片与角色图片保留在本机。源码包不附带这些私人素材。模型输出有随机性，动作次数、构图和物体细节仍需预览确认。
- 四段样片中道具提前发光。调整编剧规则后在本机重写分镜，触发动作和发光顺序得到改善，尚未将修订稿重新送入视频模型。关机回执遗失、文件占用等异常用隔离测试验证。自定义模板和 Wan 多段生成尚未在真实 GPU 上验收。
