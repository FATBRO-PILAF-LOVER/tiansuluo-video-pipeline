"""Single-process loopback launcher. Opening the studio does not start a GPU."""
import argparse
import os
import threading
import time
import webbrowser
from pathlib import Path

import requests
import uvicorn


def launch(port=8000, browser=True):
    os.chdir(Path(__file__).resolve().parent)
    url = f"http://127.0.0.1:{port}/"
    with requests.Session() as client:
        client.trust_env = False
        try:
            response = client.get(url + "openapi.json", timeout=1.5, allow_redirects=False)
        except requests.ConnectionError:
            pass
        except requests.RequestException as exc:
            raise SystemExit(f"端口 {port} 上的服务没有正常响应，请核对本机工作台或改用其他端口") from exc
        else:
            try:
                studio = response.json().get("info", {}).get("title") == "天素罗视频流水线"
            except (ValueError, AttributeError):
                studio = False
            if not studio:
                raise SystemExit(f"端口 {port} 已被占用，请用 python start.py --port 其他端口")
            print("工作台已运行", url)
            if browser:
                webbrowser.open(url)
            return

    # Browsers may abandon multiple Range requests when switching clips. Bound only
    # the drain after an explicit exit, never the lifetime of a running generation.
    server = uvicorn.Server(uvicorn.Config("server:app", host="127.0.0.1", port=port,
                                           timeout_graceful_shutdown=15, workers=1,
                                           proxy_headers=False, access_log=False))
    if browser:
        def open_when_ready():
            while not server.started and not server.should_exit:
                time.sleep(.2)
            if server.started:
                webbrowser.open(url)
        threading.Thread(target=open_when_ready, daemon=True).start()
    print(f"工作台地址 {url}  生成期间请保持本窗口及电脑运行。", flush=True)
    print("退出前请核对实例状态。关闭本地窗口不会停止远端计费。", flush=True)
    server.run()
    if not server.started:
        raise SystemExit("服务启动失败。请查看上方错误信息，或运行 python doctor.py 检查配置。")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("端口范围为 1 到 65535")
    launch(args.port, not args.no_browser)
