# -*- coding: utf-8 -*-
"""一键部署：在 AutoDL 实例上启动编剧 LLM 服务（复用镜像内置 GGUF 模型，幂等）

背景：镜像「MINIMAX-H3提速500高画质」已预置本地 Qwen GGUF 模型 + llama_cpp，
本脚本只需上传 llm_server.py 并启动服务，通过 SSH 隧道映射到本机。

步骤：
1. 动态获取实例 SSH 信息（从实例池选中的实例 snapshot 读取，不硬编码）
2. 检查 llama_cpp 是否可用（镜像已装）
3. 上传 llm_server.py 到实例 /root/tssl_llm_server.py
4. 若 8001 端口无服务，nohup 后台启动
5. 轮询验证 /v1/models 就绪

用法：.venv/Scripts/python.exe deploy_llm.py [实例UUID]
前提：实例已开机（running）
"""
import shlex
import hmac
import paramiko
import config
import os
import sys

LOCAL_SERVER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "llm_server.py")


def _get_ssh_info(instance_uuid=None):
    """动态获取 SSH 信息（host/port/password），从实例 snapshot 读取。"""
    import autodl_control as ac
    c = ac.AutoDLClient()
    uuid_ = instance_uuid or c.resolve_instance_uuid()
    snap = c.get_snapshot(uuid_)
    ssh_port = snap.get("ssh_port") or 22
    proxy_host = snap.get("proxy_host")
    password = snap.get("root_password") or ""
    if not proxy_host:
        raise RuntimeError(f"实例 {uuid_} 快照缺少 proxy_host，可能未开机")
    return {
        "hostname": proxy_host,
        "port": int(ssh_port),
        "username": "root",
        "password": password,
        "uuid": uuid_,
    }


class PinnedHostKey(paramiko.MissingHostKeyPolicy):
    """Pin a trusted OpenSSH SHA256 fingerprint before sending authentication."""
    def __init__(self, fingerprint):
        self.expected = fingerprint

    def missing_host_key(self, client, hostname, key):
        if not hmac.compare_digest(key.fingerprint, self.expected):
            raise paramiko.SSHException("SSH 主机公钥指纹不匹配，已停止连接")


def connect(instance_uuid):
    info = _get_ssh_info(instance_uuid)
    info.pop("uuid")
    client = paramiko.SSHClient()
    pin = os.getenv("TSSL_SSH_HOST_KEY_SHA256", "").strip()
    if pin:
        client.set_missing_host_key_policy(PinnedHostKey(pin))
    else:
        client.load_system_host_keys()
        client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    client.connect(**info, timeout=25, banner_timeout=25, auth_timeout=25,
                   allow_agent=False, look_for_keys=False)
    return client


def start_server(client, port):
    """仅启动本项目的服务，不停止占用端口的其他进程。"""
    port = int(port)
    python = "/root/miniconda3/bin/python"
    _, out, _ = client.exec_command(f"{python} -c 'import llama_cpp, fastapi, uvicorn'", timeout=30)
    if out.channel.recv_exit_status():
        raise RuntimeError("实例缺少编剧运行环境，请检查 llama_cpp、fastapi 和 uvicorn")
    # flock 在模型加载期间也能防止重复部署。
    env = "CUDA_VISIBLE_DEVICES='' TSSL_LLM_MODEL=" + shlex.quote(config.LLM_MODEL)
    if os.getenv("TSSL_REMOTE_GGUF"):
        env += " TSSL_REMOTE_GGUF=" + shlex.quote(os.environ["TSSL_REMOTE_GGUF"])
    command = (f"exec flock -n /root/.tssl-{port}.lock env {env} {python} "
               f"/root/tssl_llm_server.py --host 127.0.0.1 --port {port}")
    with client.open_sftp() as sftp:
        sftp.put(LOCAL_SERVER, "/root/tssl_llm_server.py")
        with sftp.open("/root/tssl_start_llm.sh", "w") as f:
            f.write(command + "\n")
    _, out, _ = client.exec_command(
        "nohup bash /root/tssl_start_llm.sh </dev/null >>/root/tssl_llm.log 2>&1 &", timeout=15)
    if out.channel.recv_exit_status():
        raise RuntimeError("编剧启动失败，请检查 /root/tssl_llm.log")


def main(instance_uuid=None):
    from llm_tunnel import ensure_tunnel
    ensure_tunnel(instance_uuid=instance_uuid)
    print("目标实例上的编剧模型已就绪")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else None)
