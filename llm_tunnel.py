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

import paramiko


def _get_ssh_info():
    import autodl_control as ac
    c = ac.AutoDLClient()
    uuid_ = c.resolve_instance_uuid()
    snap = c.get_snapshot(uuid_)
    ssh_port = snap.get("ssh_port") or 22
    proxy_host = snap.get("proxy_host") or "connect.westd.seetacloud.com"
    password = snap.get("root_password") or ""
    return {
        "hostname": proxy_host,
        "port": int(ssh_port),
        "username": "root",
        "password": password,
    }


REMOTE_LLM_PORT = 8001   # 实例上 LLM 服务端口
LOCAL_LLM_PORT = 8001    # 本机映射端口


class _Tunnel:
    def __init__(self):
        self._client = None
        self._transport = None
        self._server_sock = None
        self._stop = threading.Event()

    def start(self):
        info = _get_ssh_info()
        client = paramiko.SSHClient()
        client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        client.connect(**info, timeout=25, banner_timeout=25, auth_timeout=25)
        self._client = client
        self._transport = client.get_transport()

        # 本地监听
        self._server_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._server_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._server_sock.bind(("127.0.0.1", LOCAL_LLM_PORT))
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
                ("127.0.0.1", REMOTE_LLM_PORT),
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


def _port_alive(port):
    s = socket.socket()
    s.settimeout(1)
    try:
        s.connect(("127.0.0.1", port))
        s.close()
        return True
    except Exception:
        return False


def ensure_tunnel(remote_port=None, local_port=None):
    """确保隧道存在，返回本机 LLM base_url（http://127.0.0.1:<local>/v1）。"""
    global _tunnel, REMOTE_LLM_PORT, LOCAL_LLM_PORT
    if remote_port:
        REMOTE_LLM_PORT = remote_port
    if local_port:
        LOCAL_LLM_PORT = local_port

    with _tunnel_lock:
        if _tunnel is not None and _port_alive(LOCAL_LLM_PORT):
            return f"http://127.0.0.1:{LOCAL_LLM_PORT}/v1"

        if _tunnel is not None:
            try:
                _tunnel.close()
            except Exception:
                pass
            _tunnel = None

        _tunnel = _Tunnel()
        _tunnel.start()
        # 等监听就绪
        for _ in range(20):
            if _port_alive(LOCAL_LLM_PORT):
                break
            time.sleep(0.3)
        return f"http://127.0.0.1:{LOCAL_LLM_PORT}/v1"


if __name__ == "__main__":
    url = ensure_tunnel()
    print("LLM base_url =", url)
