"""LibTV CLI bridge. Stage named video nodes without running them, then fetch completed clips."""
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import weakref
from dataclasses import dataclass
from pathlib import Path

import module4_拼接 as media
from local_files import publish

MODEL_KEY = "star-video2.6-flash"
MODEL_NAME = "Seedance 2.6 Flash"
MINI_KEY = "star-video2-mini"
MODELS = {MODEL_KEY: MODEL_NAME, MINI_KEY: "StarVideo 2.0 Mini"}
RESOLUTIONS = {"draft": "480p", "standard": "720p", "high": "1080p"}
PROJECT = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}")
PROJECT_COMMANDS = {"create", "list", "ls", "update", "use", "unuse", "help"}
_login_lock = threading.Lock()
_login = None
_MODEL_TTL = 120
_model_lock = threading.Lock()
_cached_model = None


class _CliTimeout(RuntimeError):
    """The CLI gave no receipt. Never replay a write."""


def executable():
    name = "libtv.exe" if os.name == "nt" else "libtv"
    paths = [Path(__file__).resolve().parent / ".local" / "libtv-cli" / name,
             Path.home() / ".libtv" / name]
    for p in paths:
        if p.is_file():
            return str(p)
    if found := shutil.which(name):
        return str(Path(found).resolve())
    return None


def capabilities():
    return {"installed": bool(executable()), "model": MODEL_NAME, "models": MODELS,
            "signed_in": bool(os.getenv("LIBTV_TOKEN") or (Path.home()/".libtv"/"credentials.json").is_file()),
            "signing_in": _login is not None and _login.poll() is None}


def _env():
    # The CLI handles its own credentials. Do not forward the workbench .env to it.
    names = {"PATH", "PATHEXT", "USERPROFILE", "HOME", "SYSTEMROOT", "WINDIR", "TEMP", "TMP",
             "TMPDIR", "LOCALAPPDATA", "APPDATA", "LANG", "LIBTV_TOKEN", "LIBTV_WEBID",
             "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "COMSPEC", "PROGRAMFILES", "PROGRAMFILES(X86)"}
    return {k:v for k,v in os.environ.items() if k.upper() in names}


def login():
    global _login
    with _login_lock:
        cli = executable()
        if not cli:
            raise ValueError("尚未安装 LibTV CLI，请先按接入说明安装。")
        if _login is None or _login.poll() is not None:
            try:
                _login = subprocess.Popen([cli, "login", "web", "--open"],
                    cwd=Path.home(), env=_env(), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL, creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
            except OSError:
                raise ValueError("无法启动 LibTV 官方登录，请在本机执行 libtv login web --open") from None
        return {"started":True}


def run(*args, timeout=90):
    cli = executable()
    if not cli:
        raise ValueError("未找到 LibTV CLI，请检查本机安装。")
    try:
        # An empty working directory prevents unrelated project/group bindings from applying.
        with tempfile.TemporaryDirectory() as cwd:
            r = subprocess.run([cli, *args], cwd=cwd, env=_env(), stdin=subprocess.DEVNULL,
                               capture_output=True, timeout=timeout, check=True,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired:
        if args and args[0] in ("upload", "node"):
            raise _CliTimeout("LibTV 回执超时，请先核对画布中已有的节点。工作台不会重复发送。") from None
        raise _CliTimeout("LibTV 查询超时，请检查网络后再试。") from None
    except (OSError, subprocess.SubprocessError):
        # Raw CLI output may contain signed URLs or account information.
        raise RuntimeError("LibTV 操作未确认，请核对登录、项目权限和网络。") from None
    return r.stdout


def _failed(reply):
    # A CLI can exit successfully even when the API explicitly rejects a request.
    return isinstance(reply, dict) and (
        reply.get("success") is False or reply.get("ok") is False
        or (bool(reply.get("error")) and "success" not in reply and "ok" not in reply))


def projects():
    try:
        data = json.loads(run("project","list","--page-size","20",timeout=20))
    except _CliTimeout:
        raise ValueError("读取 LibTV 项目超时，请检查网络后刷新。") from None
    except (ValueError, RuntimeError):
        raise ValueError("读取项目失败，请完成 LibTV 登录后再刷新。") from None
    if _failed(data):
        raise ValueError("未能读取 LibTV 项目列表，请核对账号授权后刷新。")
    if isinstance(data,dict):
        data = data.get("data", data)
    if isinstance(data,dict):
        data = next((data[k] for k in ("projectMetaList","projects","items","list","records","rows") if isinstance(data.get(k),list)),None)
    if not isinstance(data, list):
        raise ValueError("未收到有效的 LibTV 项目列表，请核对账号授权后刷新。")
    result = []
    for item in data:
        if not isinstance(item,dict):
            continue
        uid = str(item.get("projectUuid") or item.get("uuid") or item.get("projectId") or item.get("id") or "")
        if PROJECT.fullmatch(uid) and uid.lower() not in PROJECT_COMMANDS:
            result.append({"id":uid,"name":str(item.get("projectName") or item.get("name") or item.get("title") or uid)[:80]})
    return result


def validate(req, durations):
    key = getattr(req, "libtv_model", MODEL_KEY)
    if key not in MODELS:
        raise ValueError("请选择支持的 LibTV 模型。")
    if key == MINI_KEY and (req.quality == "high" or any(d > 15 for d in durations)):
        raise ValueError("StarVideo 2.0 Mini 每段 4–15 秒，支持 480p 和 720p。")
    if not PROJECT.fullmatch(req.libtv_project) or req.libtv_project.lower() in PROJECT_COMMANDS:
        raise ValueError("请选择 LibTV 项目或填写画布项目 ID。")
    if req.shutdown_after or req.hosted_urls or req.allow_public_upload:
        raise ValueError("LibTV 不接收图床链接、公开传图或关机选项。")
    if req.quality not in RESOLUTIONS or not durations or any(type(d) is not int or not 4<=d<=30 for d in durations):
        raise ValueError("Seedance 2.6 Flash 每段 4–30 秒，支持 480p、720p 和 1080p。")
    state = capabilities()
    if not state["installed"]:
        raise ValueError("请先安装官方 LibTV CLI。")
    if not state["signed_in"]:
        raise ValueError("请先在本机登录 LibTV。")


def prompt(script):
    # Image numbers correspond to the ordered --left edges, not to text-only cast members.
    return re.sub(r"<Picture\s+(\d+)>", r"{{Image \1}}", script, flags=re.I)


@dataclass(frozen=True)
class _ModelLimits:
    key: tuple | None
    expires: float
    ratios: frozenset[str]
    resolutions: frozenset[str]
    seconds: tuple[int, int]
    images: tuple[int, int]


def _model_key(model):
    """Discard cached specs when the CLI, calling adapter, login or selected model changes."""
    cli = executable()
    if not cli:
        return None
    try:
        stat = Path(cli).stat()
        return (model, MODELS[model], weakref.ref(run), id(_login), stat.st_dev,
                stat.st_ino, stat.st_size, stat.st_mtime_ns)
    except (OSError, TypeError):
        return None


def _model_limits(model):
    # Share just the public video limits, never account data, project IDs or raw CLI output.
    global _cached_model
    with _model_lock:
        key = _model_key(model)
        if key and _cached_model and _cached_model.key == key and time.monotonic() < _cached_model.expires:
            return _cached_model
        _cached_model = None
        reply = json.loads(run("model", model, timeout=25))
        if _failed(reply):
            raise ValueError()
        schema = reply["schema"]
        props = schema["properties"]
        duration = props["duration"]
        seconds = (duration["min"], duration["max"])
        images = props.get("modeType", {}).get("items", {}).get("image2video", [0, 0])
        ratios = props["ratio"]["enum"]
        resolutions = props["resolution"]["enum"]
        if (schema["modelName"] != MODELS[model] or not isinstance(ratios, list)
                or not isinstance(resolutions, list) or not isinstance(images, list) or len(images) != 2
                or any(type(n) is not int for n in (*seconds, *images))
                or seconds[0] > seconds[1] or images[0] > images[1]):
            raise ValueError()
        options = [v["value"] if isinstance(v, dict) else v for v in resolutions]
        limits = _ModelLimits(key, time.monotonic() + _MODEL_TTL,
                              frozenset(("9:16", "16:9", "1:1")).intersection(
                                  v["value"] if isinstance(v, dict) else v for v in ratios),
                              frozenset(RESOLUTIONS.values()).intersection(options),
                              seconds, tuple(images))
        if not limits.ratios or not limits.resolutions:
            raise ValueError()
        if key:
            _cached_model = limits
        return limits


def preflight(project, quality, ratio, durations, count, model=MODEL_KEY):
    # Always check the exact destination first, including on a model cache hit.
    try:
        canvas = json.loads(run("project", project, timeout=25))
        if not isinstance(canvas, dict) or _failed(canvas) or canvas.get("projectUuid") != project:
            raise ValueError()
    except (TypeError, ValueError):
        raise ValueError("LibTV 返回的项目与所选画布不一致，请重新选择，未上传。") from None
    try:
        limits = _model_limits(model)
        if (ratio not in limits.ratios or RESOLUTIONS[quality] not in limits.resolutions
                or any(not limits.seconds[0] <= d <= limits.seconds[1] for d in durations)
                or (count and not limits.images[0] <= count <= limits.images[1])):
            raise ValueError()
    except (TypeError, ValueError, KeyError, AttributeError):
        raise ValueError("LibTV 模型规格有变，请检查模型、图片数量、画幅和时长，未上传。") from None


def _check_write(project, output):
    try:
        receipt = json.loads(output)
    except (ValueError, TypeError):
        return  # Some CLI versions report success only via their exit status.
    if _failed(receipt):
        raise RuntimeError("LibTV 未确认写入，请核对画布中已有的节点。工作台不会重复发送。")
    if isinstance(receipt, dict) and receipt.get("projectUuid", project) != project:
        raise RuntimeError("LibTV 写入回执的项目与所选画布不一致，已停止后续发送。请核对画布。")


def upload(project, name, png, index):
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp)/"reference.png"
        path.write_bytes(png)
        reply = run("upload", name, "-p", project, "-t", "image", "-f", str(path),
                    "--x", "0", "--y", str(index * 600))
        _check_write(project, reply)


def create(project, name, refs, script, seconds, ratio, quality, index, model=MODEL_KEY):
    params = {"model":MODELS[model],"modeType":"image2video" if refs else "text2video",
              "duration":seconds,"ratio":ratio,"resolution":RESOLUTIONS[quality]}
    args = ["node","--x","850","--y",str(index*650),"create",name,"-p",project,"-t","video"]
    for key, value in params.items():
        args.extend(["-s",f"{key}={value}"])
    for ref in refs:
        args.extend(["--left",ref])
    # A single argument also protects prompts beginning with a CLI option.
    _check_write(project, run(*args, "--prompt=" + prompt(script)))


def _download_mp4(project, name, folder):
    try:
        run("download", "-p", project, "-n", name, "-o", str(folder), timeout=180)
    except _CliTimeout:
        raise RuntimeError(f"取回 {name} 超时，请检查网络后再次取回。不会重复生成。") from None
    except (RuntimeError, ValueError):
        raise RuntimeError(f"未能取回 {name}。请核对 LibTV 登录、节点名称和生成进度后再次取回。") from None
    entries = list(folder.rglob("*"))
    files = [p for p in entries if p.suffix.lower() == ".mp4"]
    if not files:
        if any(p.suffix.lower() in {".zip", ".mov", ".webm", ".mkv"} for p in entries):
            raise RuntimeError(f"{name} 返回了其他格式。请选择只有一份 MP4 的视频节点后再次取回。")
        raise RuntimeError(f"{name} 尚无 MP4。请等画布生成完成后再次取回。")
    if len(files) != 1:
        raise RuntimeError(f"{name} 返回多份 MP4。请在画布中只选择一个成片后再次取回。")
    clip = files[0]
    if clip.is_symlink() or not clip.is_file() or not clip.resolve().is_relative_to(folder.resolve()):
        raise RuntimeError(f"{name} 的下载文件路径无效，请核对节点后再次取回。")
    return clip


def download(project, name, destination):
    """Publish only a verified result. Return its metadata to avoid decoding the file twice."""
    try:
        with tempfile.TemporaryDirectory(dir=Path(destination).resolve().parent) as temp:
            clip = _download_mp4(project, name, Path(temp))
            try:
                stats = media.inspect_clip(str(clip))
            except (ValueError, RuntimeError):
                raise RuntimeError(f"{name} 的 MP4 不完整或无法解码，请再次取回。不会重复生成。") from None
            except FileNotFoundError:
                raise RuntimeError("本机无法验片，请检查 FFmpeg 安装后再次取回。") from None
            publish(clip, destination)
            return stats
    except OSError:
        raise RuntimeError(f"保存 {name} 失败，请检查磁盘空间、目录权限和文件占用后再次取回。") from None
