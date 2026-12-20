"""Readiness check. No instance creation, power operations or billable submissions."""
import argparse
import importlib
from pathlib import Path
import sys
import tempfile


def check(online=False):
    missing = []
    for name in ("fastapi", "uvicorn", "requests", "pydantic", "multipart", "paramiko"):
        try:
            importlib.import_module(name)
        except ImportError:
            missing.append(name)
    if missing:
        raise RuntimeError("缺少依赖 " + ", ".join(missing) + "，请运行 python -m pip install -r requirements.txt")

    import config
    import server
    import module3_生成 as video
    import module4_拼接 as media
    import workflow_profiles as profiles

    caps = server.capabilities()
    print(f"[OK] 天素罗 v{caps['version']} / Python {sys.version.split()[0]}")
    config.ensure_dirs()
    for directory in (config.LOGS_DIR, config.CHARACTER_LIB_DIR, config.PROMPTS_DIR,
                      config.OUTPUTS_DIR, config.FINAL_DIR, config.UPLOAD_DIR):
        with tempfile.TemporaryDirectory(dir=directory):
            pass
    print("[OK] 数据目录可读写")
    for asset in ("index.html", "studio.css", "studio.js", "mark.svg", "poster.svg"):
        if not (Path(config.PROJECT_DIR)/"static"/asset).is_file():
            raise FileNotFoundError("前端文件不完整，请检查 " + asset)
    template = video.load_workflow_template()
    bindings = video._bindings() or {}
    n = int(bindings.get("min_images", len(bindings.get("images", []))))
    video.validate_template(template, n, False)
    wf = video.inject_prompt(template, dict(prompt="Test", duration_sec=5,
                                         ref_images=["check.png"] * n, quality="standard", seed=1))
    if not wf:
        raise ValueError("工作流不完整")
    print(f"[OK] {caps['workflow']}，图片槽位 {caps['max_images']}，仅检查本机模板")
    with tempfile.TemporaryDirectory(dir=config.OUTPUTS_DIR) as d:
        src = str(Path(d)/"source.mp4")
        out = str(Path(d)/"result.mp4")
        media._run([media._ffmpeg_path(), "-nostdin", "-loglevel", "error",
                    "-f", "lavfi", "-i", "color=c=blue:s=72x128:r=24:d=0.5",
                    "-c:v", "libx264", "-threads", "1", "-pix_fmt", "yuv420p", src])
        media.concat_shots([src, src], out, ratio="9:16")
        stats = media.inspect_clip(out)
        if stats["frames"] != 24 or not stats["audio"]:
            raise RuntimeError("FFmpeg 本地测试没有得到预期的帧数与音轨")
        media.end_frame(src)
    print("[OK] FFmpeg 解码、尾帧、拼接、补静音和 H.264 编码")
    writer = caps["writer"]
    if writer["configured"] and not (writer["provider"] == "autodl" and caps["video"] == "direct"):
        print(f"[配置] {writer['label']} / {writer['model']}（未发起编剧）")
    else:
        print("[可选] 未配置编剧，可先用原文生成。Windows x64 可在工作台的「编剧设置」安装本机编剧。")
    hosted = caps["hosted"]
    if hosted["configured"]:
        print("[配置] AutoDL 托管已填写独立令牌（未验证权限）。单次高峰估价上限"
              f" ¥{hosted['limit_fen']/100:.2f}。私有传图配置：{'齐全' if hosted['storage'] else '未配置'}")
    if caps["video"] == "unconfigured":
        if hosted["configured"]:
            print("仅使用托管时无需实例。自检不进行收费调用，请在工作台选择托管。")
            return
        print("[待配置] 可选 TSSL_HOSTED_TOKEN、TSSL_COMFYUI_URL 或 TSSL_AUTODL_TOKEN")
        if online:
            raise RuntimeError("没有可检查的视频端点")
        return
    print("[配置] 视频服务", caps["video"])
    if not online:
        print("未联网。如需只读检查已运行的视频服务，可运行 python doctor.py --online")
        return
    if caps["video"] == "direct":
        client = video.ComfyUIClient()
    else:
        import autodl_control as ac
        cloud = ac.AutoDLClient()
        pool = cloud.get_pool()
        print(f"配置池共 {len(pool)} 台，启动限价 {ac.max_hourly():g} 元/小时")
        target = None
        for instance in pool:
            uid = instance["uuid"]
            state = cloud.get_status(uid)
            print(" …" + uid[-5:], state)
            if state == "running" and not target:
                target = uid
        if not target:
            print("没有正在运行的实例，已跳过节点检查。未开机。")
            return
        client = video.ComfyUIClient(cloud.get_comfyui_url(target))
    ready = client.session.get(client.base_url + "/system_stats", timeout=15, allow_redirects=False)
    if ready.status_code != 200 or "system" not in ready.json():
        raise RuntimeError("视频服务尚未返回 ComfyUI 的系统信息，未提交任务")
    print("[OK] ComfyUI 已响应，远端队列", "空闲" if client.queue_idle() else "忙碌或状态不明")
    if caps["profile"] == "h3":
        print("画幅",client.resolve_aspect("9:16"))
        print("运动衔接", "支持" if video.supports_motion(client) else "使用尾帧方案")
    if caps["profile"] == "wan22":
        profiles.resolve_wan_models(template, client)
        print("[OK] 已找到 Wan 模型、VAE 和文本编码器")
    print("未提交工作流，未启动或关闭任何实例。")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--online",action="store_true",help="read-only status of configured services")
    try:
        check(parser.parse_args().online)
    except Exception as exc:
        # A network exception may embed a private endpoint in its message.
        msg = str(exc)[:260] if type(exc) in (RuntimeError, ValueError, FileNotFoundError) else type(exc).__name__
        print("[检查失败]", msg)
        sys.exit(1)
