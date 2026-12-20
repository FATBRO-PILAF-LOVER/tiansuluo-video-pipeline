# 选择和接入视频工作流

本文介绍自管实例和原生 ComfyUI。直接按秒生成的 [AutoDL.Art 托管工作流](hosted.md) 有独立的令牌、计价和输入要求，不需要准备实例、6006 服务或本机工作流模板。

编剧、视频服务和后期各自独立。配置写入本地 `.env`，重启工作台生效。请在生成前用 `python doctor.py` 检查模板。服务已运行时可用 `python doctor.py --online` 做只读检查。

| 场景 | 建议选择 | 参考图与接续 | 验证情况 |
| --- | --- | --- | --- |
| 已有配套 H3 镜像，需要定妆图、多角色或环境音 | `h3` | 至多 9 个参考项，最多 2 张场景图。可用运动衔接或尾帧 | 已在 AutoDL 的配套镜像上生成单片和连续故事 |
| 已有原生 ComfyUI，可自己准备模型 | `wan22` | 零或一张起始图，后续可用上一段尾帧 | 真实 GPU 单片已取回，三段流程用模拟服务验证 |
| 已有能稳定生成 MP4 的其他模板 | `custom` | 根据映射定义图槽、画幅和时长 | 已测字段注入与生成前校验，请自行验证服务端节点和权重 |

## H3

内置 [H3 API 工作流](../workflow/captured_workflow_api.json) 需要配套版本的 MiniMax H3、Zealman、Easy Use、JPS 等节点，以及图内声明的模型、视频和音频 VAE 与 LoRA。普通 ComfyUI 安装通常缺少这些组件。可以在自己的服务上先跑通兼容模板，再把它以 **API 格式** 导出，通过 `TSSL_WORKFLOW_PATH` 指定。使用普通画布 JSON 会在开机前报错。

本版保留已出片的 8 步加速基础图，提交前移除 RTX 超分分支，清除模板自带的旧媒体槽位。工作台从节点实际选项选择画幅，按生成分辨率做小幅裁切或补边。可在 [AutoDL 应用市场](https://www.autodl.art/app/market/306) 比较带有对应节点和权重的镜像。切换供应商或镜像前请核对节点、模型文件名、用量和授权。

### 自动衔接怎么选

1. 一次编写整条故事。上一段的结束画面成为下一段的开场描述。每段带入同一份角色表和所选图片。环境图用于布景，纯文字角色不占图号。
2. 服务提供完整的 `MiniMaxH3MotionContext`、`SaveLatent`、`LoadLatent`、`Trim` 节点时，自动模式会为同一任务的连续镜头保留运动上下文。使用前一段 22 帧画面和 18 帧音频上下文，裁去重复部分。这些缓存位于对应服务的输出目录，故障恢复时需要原实例。
3. 没有上述节点时，若有额外图片槽，会在本机提取上一段的尾帧作为下一段的构图参考。图槽用完时自动模式允许独立镜头。手动强制尾帧但没有空槽时会提前报错。
4. 选择「这一段切换镜头」会跳过该处的画面继承。重拍时使用已保留原片的尾帧衔接，不依赖旧实例仍持有运动缓存。
5. 原片进入 `outputs/`，成片进入 `final/`。本机 FFmpeg 按固定帧率校准画面与声音时间轴，无声段补静音，统一编码为 H.264 和 AAC。声轨替换只重编码音频。

### AutoDL 配置与费用

使用[应用实例 API](https://autodl.art/docs/app_api/) 管理已有的应用实例，需要可访问的 6006 ComfyUI 服务。`TSSL_AUTODL_TOKEN` 仅发往 AutoDL 管理和钱包接口。ComfyUI 的独立认证使用 `TSSL_COMFYUI_TOKEN`。不要把管理令牌填入视频或编剧接口。

- 最稳妥的配置是设置单机 `TSSL_AUTODL_INSTANCE_UUID`。若启用了显式实例池，实例池优先于单机。
- 多台可替代的实例可配置 `TSSL_INSTANCE_POOL=[{"uuid":"your-primary","priority":0},{"uuid":"your-backup","priority":1}]`。数值小的优先。请确保同池的节点和权重兼容。
- 留空时自动发现仅精确匹配 `TSSL_AUTODL_APP_NAME`，默认值是 `MINIMAX-H3提速500高画质`。其他工作流需明确指定目标、池或应用名。设 `TSSL_INSTANCE_POOL_ENABLED=0` 时必须指定单机。
- 优先复用运行中的可用目标。自动开机前检查按量单价，无法取得价格时停止。一台明确缺货时可继续尝试池内合规目标。响应不明、状态未知或启动超时时停止，不会直接换卡。
- `shutdown_by_starting_error` 表示平台报告开机失败并停止。工作台会结束本次等待，下一次明确发起的连接会跳过仍处于该状态的实例。单机持续处于该状态时先看控制台。
- 空闲关机要求本进程确认启动、没有活动或受保护的任务，而且远端队列为空。网络断开、服务退出、主机睡眠等情况下请去控制台确认费用。保留文件、磁盘和实例会遵循平台自身的计费及保留规则。
- 主机运行和视频接口就绪之间可能相隔一分钟以上。界面会显示等待阶段及耗时。关机请求一旦发出，就停止自动重发，回执丢失时请及时到控制台核实。

## Wan 2.2 5B

```dotenv
TSSL_COMFYUI_URL=http://127.0.0.1:8188
TSSL_WORKFLOW=wan22
```

[内置 API 模板](../workflow/wan22_5b_api.json) 采用 ComfyUI 原生节点，参照 [Wan2.2 官方指南](https://docs.comfy.org/tutorials/video/wan/wan2_2) 使用以下权重。

| ComfyUI 模型目录 | 文件 | 覆盖变量 |
| --- | --- | --- |
| diffusion_models | `wan2.2_ti2v_5B_fp16.safetensors` | `TSSL_WAN_UNET` |
| text_encoders | `umt5_xxl_fp8_e4m3fn_scaled.safetensors` | `TSSL_WAN_CLIP` |
| vae | `wan2.2_vae.safetensors` | `TSSL_WAN_VAE` |

工作台从加载节点的可选项匹配文件名。存在同名文件时请填入包含子目录的实际下拉选项。该模板按 24 fps 和 4n+1 帧数生成，视频本身不合成声音，可在成片后添加本地配乐。首帧中应只出现预期画面，三视图可能让多个视角一起出现在画面中。不会自动下载或替换视频模型。

## 自定义模板

先在受信任的 ComfyUI 上生成 MP4，保存 API 格式 JSON。请移除固定素材、凭据和不应执行的节点。映射只改写指定标量字段，其他节点仍会照原图执行。下例是映射格式，节点号需要换成你的模板中的实际值。

```dotenv
TSSL_WORKFLOW=custom
TSSL_WORKFLOW_PATH=/path/to/your-api-graph.json
TSSL_WORKFLOW_BINDINGS=/path/to/your-bindings.json
```

```json
{
  "name": "自管视频",
  "prompt": ["6", "text"],
  "seed": ["3", "seed"],
  "width": ["8", "width"],
  "height": ["8", "height"],
  "frames": ["8", "length"],
  "fps": 24,
  "stride": 4,
  "offset": 1,
  "images": [["7", "image"]],
  "min_images": 1,
  "allow_tail_frame": false
}
```

- 必需 `prompt`、`seconds` 或 `frames`，以及 `aspect_ratio` 或一对 `width`、`height`。每个目标填 `[节点号, 输入名]`。已有连线时请找到上游的标量输入。
- `frames` 取最接近秒数乘帧率的合法帧数，形式为 `stride × n + offset`。fps、stride、offset 默认是 24、1、0。仅需要秒数时可改为 `"seconds": ["8", "seconds"]`。
- 画幅下拉框可用 `"aspect_ratio": ["8", "ratio"]` 配合 `"ratios": {"9:16":"portrait","16:9":"landscape","1:1":"square"}`。
- 纯文生视频可省略图片字段。`min_images` 默认等于图槽数。只有当节点确实允许空字符串时才能减少必填图数。只有模板可接收额外尾帧时才开启 `allow_tail_frame`。不支持自定义工作流复用 H3 的运动缓存。
- 模板需返回可通过 `/view` 读取的 MP4，输出可位于 history 的 `videos`、`gifs` 或 `images`。建议只有一个最终 MP4 输出。工作流或映射发生变化时会阻止旧任务继续提交新分段。

## 旧版实例编剧

`TSSL_WRITER=autodl` 仅适合有预装 GGUF、llama_cpp 和 Python 环境的兼容镜像。单独预览剧本只连接已运行的实例。确认视频生成后若需依赖实例编剧，则先开机再写剧本。首次请求可能通过 SSH 上传 `llm_server.py` 和启动脚本，在实例的回环端口启动 CPU 编剧，并经 SSH 隧道访问。服务端默认端口 8001，可通过 `TSSL_LLM_REMOTE_PORT`、`TSSL_LLM_LOCAL_PORT` 修改。远端 GGUF 可通过 `TSSL_REMOTE_GGUF` 指定。

建议通过可信途径核对并设置 `TSSL_SSH_HOST_KEY_SHA256`，格式为 OpenSSH 的 `SHA256:...`。未设置时沿用兼容模式，检查系统已知主机并在本次连接中接受新主机。多机各自指纹可能不同。无 SSH 或要在关机时编剧，优先使用本机或独立接口。
