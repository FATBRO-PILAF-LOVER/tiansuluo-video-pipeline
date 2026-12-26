"""OpenAI-compatible writer selection and demand-loaded, offline llama.cpp runtime."""
import atexit
import os
import json
import socket
import subprocess
import time
import secrets
import threading
from contextlib import contextmanager, ExitStack
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

import requests

import config
from setup_writer import BUILD, DEST, MODEL


def local_files():
    exe = os.getenv("TSSL_WRITER_BIN", "")
    model = Path(os.getenv("TSSL_WRITER_GGUF") or DEST / MODEL)
    flavor = os.getenv("TSSL_WRITER_ENGINE", "auto").lower()
    options = ["vulkan", "cpu"] if flavor == "auto" else [flavor]
    if any(x not in ("cpu", "vulkan") for x in options):
        raise ValueError("TSSL_WRITER_ENGINE 支持 auto、vulkan 和 cpu")
    candidates = [Path(exe)] if exe else [DEST / f"{BUILD}-{x}/llama-server.exe" for x in options]
    binary = next((p for p in candidates if p.is_file()), None)
    return binary, model


def provider():
    mode = os.getenv("TSSL_WRITER", "auto").lower()
    if mode == "auto":
        if config.LLM_BASE_URL:
            return "external"
        binary, model = local_files()
        return "local" if binary and model.is_file() else "autodl"
    if mode not in ("local", "external", "autodl"):
        raise ValueError("TSSL_WRITER 支持 auto、local、external 或 autodl")
    return mode


def status():
    mode = provider()
    binary, model = local_files()
    if mode == "local":
        return {"provider": mode, "label": "本机编剧", "model": model.stem,
                "configured": bool(binary and model.is_file())}
    return {"provider": mode, "label": "独立编剧接口" if mode == "external" else "实例编剧",
            "model": config.LLM_MODEL, "configured": bool(
                config.LLM_BASE_URL if mode == "external" else os.environ.get("TSSL_AUTODL_TOKEN"))}


def _local_options():
    """An explicit binary or engine stays pinned. Auto can fall back to an installed CPU build."""
    binary, model = local_files()
    if not binary or not model.is_file():
        raise RuntimeError("缺少本机编剧模型或 llama-server，请先运行 setup_writer.py")
    yield binary, model
    if not os.getenv("TSSL_WRITER_BIN") and os.getenv("TSSL_WRITER_ENGINE", "auto").lower() == "auto":
        cpu = DEST / f"{BUILD}-cpu/llama-server.exe"
        if cpu != binary and cpu.is_file():
            yield cpu, model


@contextmanager
def _parent_guard(proc):
    """Close our Windows child on abrupt workbench exit. Without a job, never keep it idle."""
    if os.name != "nt" or not hasattr(proc, "_handle"):
        yield False
        return
    import ctypes as ct
    from ctypes.wintypes import DWORD, HANDLE

    # JOBOBJECT_EXTENDED_LIMIT_INFORMATION. Only LimitFlags is nonzero.
    class Limits(ct.Structure):
        _fields_ = [("times", ct.c_int64 * 2), ("flags", DWORD),
                    ("working_set", ct.c_size_t * 2), ("process_limit", DWORD),
                    ("affinity", ct.c_size_t), ("classes", DWORD * 2),
                    ("io", ct.c_uint64 * 6), ("memory", ct.c_size_t * 4)]

    kernel = ct.WinDLL("kernel32")
    kernel.CreateJobObjectW.restype = HANDLE
    job = kernel.CreateJobObjectW(None, None)
    try:
        limits = Limits(flags=0x2000)  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        protected = bool(job and kernel.SetInformationJobObject(
            HANDLE(job), 9, ct.byref(limits), ct.sizeof(limits))
            and kernel.AssignProcessToJobObject(HANDLE(job), HANDLE(int(proc._handle))))
        yield protected
    finally:
        if job:
            kernel.CloseHandle(HANDLE(job))


@dataclass
class _Engine:
    address: tuple = field(repr=False)
    process: subprocess.Popen
    protected: bool

    def __iter__(self):
        return iter(self.address)


@contextmanager
def _launch(exe, model):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    url = f"http://127.0.0.1:{port}/v1"
    alias = "local-writer"
    layers = "0" if "-cpu" in exe.parent.name else os.getenv("TSSL_WRITER_GPU_LAYERS") or "auto"
    command = [
        str(exe.resolve()), "-m", str(model.resolve()), "--alias", alias,
        "--host", "127.0.0.1", "--port", str(port), "--offline",
        "-c", "6144", "-np", "1", "-t", str(max(1, min(6, (os.cpu_count() or 4)//2))),
        "-ngl", layers, "--cache-ram", "0", "--no-ui", "--no-slots", "--no-warmup",
    ]
    # Only this child and its caller know the per-process loopback credential.
    nonce = secrets.token_urlsafe(32)
    env = {k:v for k,v in os.environ.items() if k.upper() in {
        "SYSTEMROOT","WINDIR","PATH","TEMP","TMP","USERPROFILE","LOCALAPPDATA","HOME",
        "APPDATA","PROGRAMDATA","LD_LIBRARY_PATH","VULKAN_SDK","XDG_RUNTIME_DIR","LANG"}}
    env["LLAMA_API_KEY"] = nonce
    with requests.Session() as probe, ExitStack() as cleanup:
        probe.trust_env = False
        probe.headers.update({"Authorization": "Bearer " + nonce})
        proc = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, env=env, cwd=exe.resolve().parent,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        try:
            protected = cleanup.enter_context(_parent_guard(proc))
            end = time.monotonic() + int(os.getenv("TSSL_WRITER_START_TIMEOUT") or 240)
            while time.monotonic() < end:
                if proc.poll() is not None:
                    raise RuntimeError(f"编剧引擎退出（{proc.returncode}），请检查模型、内存或驱动")
                try:
                    health = probe.get(url[:-3]+"/health", timeout=(.3, 5), allow_redirects=False)
                    if health.status_code == 200:
                        resp = probe.get(url + "/models", timeout=5, allow_redirects=False)
                        if resp.status_code == 200 and any(m.get("id") == alias for m in resp.json().get("data", [])):
                            break
                except (requests.RequestException, ValueError):
                    pass
                time.sleep(.5)
            else:
                raise RuntimeError("编剧引擎启动超时，可检查内存或调整 TSSL_WRITER_START_TIMEOUT")
            if protected:
                # Never keep a server resident if the executable ignores LLAMA_API_KEY.
                try:
                    anonymous = probe.get(url + "/models", headers={"Authorization": None},
                                          timeout=3, allow_redirects=False)
                    protected = anonymous.status_code in (401, 403)
                except requests.RequestException:
                    protected = False
            yield _Engine((url, alias, nonce), proc, protected)
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(8)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()


@contextmanager
def local_server():
    """Retry startup only. A failed writing request is never sent to a second service."""
    errors = []
    for binary, model in _local_options():
        stack = ExitStack()
        try:
            endpoint = stack.enter_context(_launch(binary, model))
        except (OSError, RuntimeError) as exc:
            errors.append(f"{binary.parent.name} {exc}")
            continue
        with stack:
            yield endpoint
        return
    raise RuntimeError("本机编剧未就绪。" + "。".join(errors))


def _keep_alive():
    if os.getenv("TSSL_WRITER_BIN"):  # User-supplied servers retain one-call lifetime.
        return 0
    try:
        return min(120, max(0, int(os.getenv("TSSL_WRITER_KEEP_ALIVE", "90"))))
    except ValueError:
        return 0


def _engine_key():
    def identity(path):
        info = path.stat()
        return path.resolve(), info.st_ino, info.st_size, info.st_mtime_ns
    options = tuple((identity(binary), identity(model)) for binary, model in _local_options())
    return options, os.getenv("TSSL_WRITER_GPU_LAYERS")


@dataclass
class _Idle:
    engine: _Engine
    key: tuple
    until: float
    timer: threading.Timer
    cleanup: ExitStack


_writer_lock = threading.Lock()
_idle_lock = threading.Lock()
_idle = None
_shutdown_epoch = 0


def _expire():
    global _idle
    with _idle_lock:
        # A cancelled callback may already have started when the next draft arrived.
        if _idle and _idle.timer is threading.current_thread():
            old, _idle = _idle, None
            old.cleanup.close()


def shutdown_local():
    """Release an idle writer now. An active request can finish but cannot re-arm its timer."""
    global _idle, _shutdown_epoch
    with _idle_lock:
        _shutdown_epoch += 1
        if _idle:
            old, _idle = _idle, None
            old.timer.cancel()
            old.cleanup.close()


atexit.register(shutdown_local)


@contextmanager
def _warm_server():
    """Reuse the local engine only. Every draft still sends its complete current request."""
    global _idle
    with _writer_lock:
        with _idle_lock:
            previous, _idle = _idle, None
            epoch = _shutdown_epoch
            if previous:
                previous.timer.cancel()
        with previous.cleanup if previous else ExitStack() as stack:
            ttl = _keep_alive()
            key = _engine_key() if ttl else None
            if (previous and previous.key == key and time.monotonic() < previous.until
                    and previous.engine.process.poll() is None):
                engine = previous.engine
            else:
                stack.close()
                engine = stack.enter_context(local_server())
            # Any exception during writing unwinds the stack, with no retry or fallback.
            yield engine
            if not ttl or not engine.protected or engine.process.poll() is not None:
                return
            with _idle_lock:
                if epoch != _shutdown_epoch:
                    return
                timer = threading.Timer(ttl, _expire)
                timer.daemon = True
                try:
                    timer.start()
                except RuntimeError:
                    return  # No timer available. ExitStack still closes the child.
                _idle = _Idle(engine, key, time.monotonic() + ttl, timer, stack.pop_all())


@contextmanager
def endpoint(instance_uuid):
    mode = provider()
    if mode == "local":
        with _warm_server() as (url, name, nonce):
            yield mode, url, name, nonce
        return
    shutdown_local()
    if mode == "external":
        url = config.LLM_BASE_URL
        if not url:
            raise RuntimeError("外部编剧缺少 TSSL_LLM_BASE_URL")
    else:
        import llm_tunnel
        url = llm_tunnel.ensure_tunnel(instance_uuid=instance_uuid)
    yield mode, url, config.LLM_MODEL, (config.LLM_API_KEY if mode == 'external' else '')


def _stream_text(response, on_text):
    """Use only completed local SSE events. Never use a partial message as a draft."""
    text = ""
    last_update = None
    finished = False
    for raw in response.iter_lines(chunk_size=256):
        line = raw.decode("utf-8").strip()
        if not line.startswith("data:"):
            continue
        event = line[5:].strip()
        if event == "[DONE]":
            finished = True
            break
        try:
            chunk = json.loads(event)
            if chunk.get("choices") == [] and "usage" in chunk:
                continue
            choice = chunk["choices"][0]
            piece = choice.get("delta", {}).get("content") or ""
            if not isinstance(piece, str):
                raise TypeError()
        except (ValueError, AttributeError, TypeError, KeyError, IndexError) as exc:
            raise ValueError("本机编剧返回了无法识别的流式消息，未采用未完成的剧本") from exc
        reason = choice.get("finish_reason")
        if reason and reason != "stop":
            raise ValueError("编剧输出被截断，请缩短输入后重试")
        finished = finished or reason == "stop"
        if piece:
            text += piece
            now = time.monotonic()
            if last_update is None or now - last_update >= 1:
                on_text(text)
                last_update = now
    if not finished or not text.strip():
        raise RuntimeError("本机编剧连接中断，未采用不完整的剧本，也未重复请求")
    on_text(text)
    return text.strip()


def complete(system, user, *, instance_uuid=None, schema=None, on_text=None):
    with endpoint(instance_uuid) as (mode, url, model, key):
        local = urlsplit(url).hostname in {"127.0.0.1", "::1", "localhost"}
        headers = {}
        if key and key != "EMPTY":
            headers["Authorization"] = f"Bearer {key}"
        body = {"model": model, "temperature": 0.55, "max_tokens": 2800,
                "messages": [{"role": "system", "content": system},
                             {"role": "user", "content": user}]}
        if schema and mode == "local":
            body["response_format"] = {"type": "json_schema", "json_schema": {
                "name": "shot_plan", "strict": True, "schema": schema}}
        streaming = mode == "local" and on_text is not None
        if streaming:
            body["stream"] = True
        with requests.Session() as http:
            http.trust_env = not local
            resp = http.post(url.rstrip("/") + "/chat/completions", headers=headers, json=body,
                             timeout=(10, int(os.getenv("TSSL_WRITER_TIMEOUT") or (1200 if mode=="local" else 480))),
                             allow_redirects=False, stream=streaming)
            if streaming:
                try:
                    if resp.status_code == 200:
                        if "application/json" not in resp.headers.get("Content-Type", "").lower():
                            return _stream_text(resp, on_text)
                        # A custom local engine may return a regular response to the same request.
                        _ = resp.content
                finally:
                    resp.close()
        if resp.status_code != 200:
            raise RuntimeError(f"编剧接口返回 HTTP {resp.status_code}，请检查模型、上下文和服务端日志")
        try:
            choice = resp.json()["choices"][0]
            text = (choice["message"]["content"] or "").strip()
        except (IndexError, ValueError, KeyError, AttributeError, TypeError) as exc:
            raise ValueError("编剧接口未返回标准消息内容") from exc
        if not text or choice.get("finish_reason") == "length":
            raise ValueError("编剧结果为空或被截断，请缩短输入后重试")
        return text
