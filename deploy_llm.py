# -*- coding: utf-8 -*-
"""一键部署：在 AutoDL 实例上启动编剧 LLM 服务（复用镜像内置 GGUF 模型，幂等）

背景：镜像「MINIMAX-H3提速500高画质」已预置本地 Qwen GGUF 模型 + llama_cpp，
本脚本只需上传 llm_server.py 并启动服务，通过 SSH 隧道映射到本机。

步骤：
1. 动态获取实例 SSH 信息（从实例池选中的实例 snapshot 读取，不硬编码）
2. 检查 llama_cpp 是否可用（镜像已装）
3. 上传 llm_server.py 到实例 /root/
4. 若 8001 端口无服务，nohup 后台启动
5. 轮询验证 /v1/models 就绪

用法：.venv/Scripts/python.exe deploy_llm.py [实例UUID]
前提：实例已开机（running）
"""
import paramiko
import time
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


_SSH = None


def _ssh():
    """复用 SSH 连接（惰性建立）。"""
    global _SSH
    if _SSH is None:
        info = _get_ssh_info()
        print(f"连接实例 SSH: {info['hostname']}:{info['port']} (uuid={info['uuid'][:12]})")
        cli = paramiko.SSHClient()
        cli.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        cli.connect(**{k: v for k, v in info.items() if k != "uuid"},
                    timeout=30, banner_timeout=30, auth_timeout=30)
        _SSH = cli
    return _SSH


def _ssh_cmd(cmd, timeout=60):
    cli = _ssh()
    _, so, se = cli.exec_command(cmd, timeout=timeout)
    o = so.read().decode(errors="replace").strip()
    e = se.read().decode(errors="replace").strip()
    return o, e


def _upload(local, remote):
    cli = _ssh()
    sftp = cli.open_sftp()
    sftp.put(local, remote)
    sftp.close()


def check_llama_cpp():
    o, e = _ssh_cmd("/root/miniconda3/bin/python -c 'import llama_cpp; print(\"llama_cpp\", llama_cpp.__version__)' 2>&1")
    print("=== llama_cpp 检查 ===")
    print(o)
    if "llama_cpp" in o:
        return True
    print("[warn] llama_cpp 未装，尝试安装 ...")
    o, e = _ssh_cmd("/root/miniconda3/bin/python -m pip install llama-cpp-python -q 2>&1 | tail -3", timeout=300)
    print(o)
    return False


def start_server():
    o, _ = _ssh_cmd("curl -sS --max-time 3 http://127.0.0.1:8001/v1/models 2>&1 | head -3")
    if '"object"' in o:
        print("8001 已有服务，跳过启动")
        return
    print("启动 LLM 服务（独立脚本 + nohup）...")
    # 关键：用独立 start_llm.sh 脚本 + nohup 启动，
    # 直接 exec_command "nohup python ... &" 的进程会随 SSH 会话关闭而被清理。
    start_script = """#!/bin/bash
pkill -f llm_server.py 2>/dev/null
sleep 1
cd /root
/root/miniconda3/bin/python /root/llm_server.py --host 0.0.0.0 --port 8001 >> /root/llm_server.log 2>&1
"""
    cli = _ssh()
    sftp = cli.open_sftp()
    with sftp.open("/root/start_llm.sh", "w") as f:
        f.write(start_script)
    sftp.close()
    cli.exec_command("chmod +x /root/start_llm.sh")
    cli.exec_command("nohup bash /root/start_llm.sh > /dev/null 2>&1 &")
    print("已后台启动，日志 /root/llm_server.log")


def wait_ready(timeout=300):
    print("=== 等待 LLM 就绪（加载 GGUF 模型约 30-60 秒）===")
    start = time.time()
    while time.time() - start < timeout:
        o, _ = _ssh_cmd("curl -sS --max-time 5 http://127.0.0.1:8001/v1/models 2>&1 | head -3")
        if "Qwen" in o or '"object"' in o:
            print("LLM 就绪！")
            print(o)
            return True
        lg, _ = _ssh_cmd("tail -2 /root/llm_server.log 2>/dev/null")
        print(f"[{int(time.time()-start)}s] 未就绪 | {lg[:120]}")
        time.sleep(10)
    print("等待超时，请检查 /root/llm_server.log")
    return False


def main():
    instance_uuid = sys.argv[1] if len(sys.argv) > 1 else None
    print("==== 部署编剧 LLM（复用镜像内置 Qwen GGUF，幂等）====")
    check_llama_cpp()
    _upload(LOCAL_SERVER, "/root/llm_server.py")
    print("已上传 llm_server.py")
    start_server()
    wait_ready()
    if _SSH:
        _SSH.close()


if __name__ == "__main__":
    main()
