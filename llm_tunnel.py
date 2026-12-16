# -*- coding: utf-8 -*-
"""LLM SSH 隧道管理 — 把实例上的 LLM 服务端口转发到本机 localhost

AutoDL 应用实例只固定转发 6006(ComfyUI)/6008(控制面板)，自定义端口无法直接外网访问。
因此用 SSH 本地端口转发（paramiko）把实例的 LLM 端口(8001)映射到本机 127.0.0.1:8001。

实现：参考 paramiko 官方 forward.py ——
  1. 本地开 socket 监听 127.0.0.1:LOCAL_PORT
  2. 每来一个连接，通过 SSH transport.open_channel('direct-tcpip') 连到远端 REMOTE
  3. 双向 select 转发数据

用法：
    from llm_tunnel import ensure_tunnel
    base_url = ensure_tunnel()   # -> http://127.0.0.1:8001/v1
"""
import threading
import time
import socket
import select

import requests
import config
import deploy_llm


class _Tunnel:
    def __init__(self, uid, remote, local):
        self.target = (uid, remote, local)
        self._client = None
        self._transport = None
        self._server_sock = None
        self._stop = threading.Event()

    def start(self):
        uid, remote, local = self.target
        client = self._client = deploy_llm.connect(uid)
        self._transport = client.get_transport()

        # 本地监听
        self._server_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._server_sock.bind(("127.0.0.1", local))
        self._server_sock.listen(16)
        self._server_sock.settimeout(1.0)

        t = threading.Thread(target=self._accept_loop, daemon=True)
        t.start()

    def _accept_loop(self):
        while not self._stop.is_set():
            try:
                conn, _ = self._server_sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(target=self._handle, args=(conn,), daemon=True).start()

    def _handle(self, local_conn):
        chan = None
        try:
            chan = self._transport.open_channel(
                "direct-tcpip",
                ("127.0.0.1", self.target[1]),
                local_conn.getpeername(),
            )
        except Exception:
            local_conn.close()
            return
        if chan is None:
            local_conn.close()
            return

        # 双向转发
        try:
            while not self._stop.is_set():
                r, _, _ = select.select([local_conn, chan], [], [], 1.0)
                if local_conn in r:
                    data = local_conn.recv(65536)
                    if len(data) == 0:
                        break
                    chan.sendall(data)
                if chan in r:
                    data = chan.recv(65536)
                    if len(data) == 0:
                        break
                    local_conn.sendall(data)
        except Exception:
            pass
        finally:
            try:
                chan.close()
            except Exception:
                pass
            try:
                local_conn.close()
            except Exception:
                pass

    def close(self):
        self._stop.set()
        try:
            if self._server_sock:
                self._server_sock.close()
        except Exception:
            pass
        try:
            if self._client:
                self._client.close()
        except Exception:
            pass


_tunnel = None
_tunnel_lock = threading.Lock()


def _model_ready(url):
    with requests.Session() as session:
        session.trust_env = False
        try:
            r = session.get(url + "/models", timeout=6, allow_redirects=False)
        except requests.RequestException:
            return False
        if r.status_code != 200 or not any(
                m.get("id") == config.LLM_MODEL for m in r.json().get("data", [])):
            raise RuntimeError("远端编剧服务的模型不匹配，请检查端口及 TSSL_LLM_MODEL")
        return True


def ensure_tunnel(remote_port=None, local_port=None, *, instance_uuid=None):
    global _tunnel
    import autodl_control as ac
    uid = instance_uuid or ac.AutoDLClient().resolve_instance_uuid()
    remote = remote_port or config.LLM_REMOTE_PORT
    local = local_port or config.LLM_LOCAL_PORT
    url = f"http://127.0.0.1:{local}/v1"
    with _tunnel_lock:
        if _tunnel:
            if (_tunnel.target == (uid, remote, local) and _tunnel._transport.is_active()
                    and _model_ready(url)):
                return url
            _tunnel.close()
            _tunnel = None
        tunnel = _Tunnel(uid, remote, local)
        try:
            tunnel.start()
            if not _model_ready(url):
                deploy_llm.start_server(tunnel._client, remote)
                deadline = time.monotonic() + 180
                while not _model_ready(url):
                    if time.monotonic() >= deadline or not tunnel._transport.is_active():
                        raise RuntimeError("编剧模型未就绪，请检查 /root/tssl_llm.log 或使用原文生成")
                    time.sleep(3)
            _tunnel = tunnel
            return url
        except Exception:
            tunnel.close()
            raise
