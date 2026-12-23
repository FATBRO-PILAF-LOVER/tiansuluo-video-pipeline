"""LibTV CLI bridge. Stage named video nodes without running them, then fetch completed clips."""
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
from pathlib import Path

import module4_拼接 as media
from local_files import publish

MODEL_KEY = "star-video2.6-flash"
MODEL_NAME = "Seedance 2.6 Flash"
RESOLUTIONS = {"draft": "480p", "standard": "720p", "high": "1080p"}
PROJECT = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}")
PROJECT_COMMANDS = {"create", "list", "ls", "update", "use", "unuse", "help"}
_login_lock = threading.Lock()
_login = None


def executable():
    name = "libtv.exe" if os.name == "nt" else "libtv"
    paths = [Path(__file__).resolve().parent / ".local" / "libtv-cli" / name,
             Path.home() / ".libtv" / name]
    if found := shutil.which(name):
        paths.append(Path(found).resolve())
    return next((str(p) for p in paths if p.is_file()), None)


def capabilities():
    return {"installed": bool(executable()), "model": MODEL_NAME,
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
        if not executable():
            raise ValueError("尚未安装 LibTV CLI，请先按接入说明安装。")
        if not capabilities()["signing_in"]:
            try:
                _login = subprocess.Popen([executable(), "login", "web", "--open"],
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
    except (OSError, subprocess.SubprocessError):
        # Raw CLI output may contain signed URLs or account information.
        raise RuntimeError("LibTV 操作未确认，请核对登录、项目权限和网络。") from None
    return r.stdout


def projects():
    try:
        data = json.loads(run("project","list","--page-size","20",timeout=20))
    except (ValueError, RuntimeError):
        raise ValueError("读取项目失败，请完成 LibTV 登录后再刷新。") from None
    if isinstance(data,dict):
        data = data.get("data", data)
    if isinstance(data,dict):
        data = next((data[k] for k in ("projectMetaList","projects","items","list","records","rows") if isinstance(data.get(k),list)),[])
    result = []
    for item in data if isinstance(data,list) else []:
        if not isinstance(item,dict):
            continue
        uid = str(item.get("projectUuid") or item.get("uuid") or item.get("projectId") or item.get("id") or "")
        if PROJECT.fullmatch(uid):
            result.append({"id":uid,"name":str(item.get("projectName") or item.get("name") or item.get("title") or uid)[:80]})
    return result


def validate(req, durations):
    if not PROJECT.fullmatch(req.libtv_project) or req.libtv_project.lower() in PROJECT_COMMANDS:
        raise ValueError("请选择 LibTV 项目或填写画布项目 ID。")
    if req.shutdown_after or req.hosted_urls or req.allow_public_upload:
        raise ValueError("LibTV 不接收图床链接、公开传图或关机选项。")
    if req.quality not in RESOLUTIONS or not durations or any(type(d) is not int or not 4<=d<=30 for d in durations):
        raise ValueError("Seedance 2.6 Flash 每段 4–30 秒，支持 480p、720p 和 1080p。")
    if not capabilities()["installed"]:
        raise ValueError("请先安装官方 LibTV CLI。")
    if not capabilities()["signed_in"]:
        raise ValueError("请先在本机登录 LibTV。")


def prompt(script):
    # Image numbers correspond to the ordered --left edges, not to text-only cast members.
    return re.sub(r"<Picture\s+(\d+)>", r"{{Image \1}}", script, flags=re.I)


def preflight(project, quality, ratio, durations, count):
    try:
        canvas = json.loads(run("project", project, timeout=25))
        if not isinstance(canvas, dict) or canvas.get("projectUuid") != project:
            raise ValueError()
    except (TypeError, ValueError):
        raise ValueError("LibTV 返回的项目与所选画布不一致，请重新选择，未上传。") from None
    try:
        schema = json.loads(run("model",MODEL_KEY,timeout=25))["schema"]
        props = schema["properties"]
        lengths = props["duration"]
        resolutions = [v["value"] if isinstance(v,dict) else v for v in props["resolution"]["enum"]]
        if (schema["modelName"] != MODEL_NAME or ratio not in props["ratio"]["enum"]
                or RESOLUTIONS[quality] not in resolutions or
                any(not lengths["min"] <= d <= lengths["max"] for d in durations)):
            raise ValueError()
        if count:
            lo, hi = props["modeType"]["items"]["image2video"]
            if not lo <= count <= hi:
                raise ValueError()
    except (TypeError, ValueError, KeyError, IndexError):
        raise ValueError("LibTV 模型规格有变，请检查模型、图片数量、画幅和时长，未上传。") from None


def upload(project, name, png, index):
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp)/"reference.png"
        path.write_bytes(png)
        run("upload",name,"-p",project,"-t","image","-f",str(path),"--x","0","--y",str(index*600))


def create(project, name, refs, script, seconds, ratio, quality, index):
    params = {"model":MODEL_NAME,"modeType":"image2video" if refs else "text2video",
              "duration":seconds,"ratio":ratio,"resolution":RESOLUTIONS[quality]}
    args = ["node","--x","850","--y",str(index*650),"create",name,"-p",project,"-t","video"]
    for key, value in params.items():
        args.extend(["-s",f"{key}={value}"])
    for ref in refs:
        args.extend(["--left",ref])
    # A single argument also protects prompts beginning with a CLI option.
    run(*args,"--prompt="+prompt(script))


def download(project, name, destination):
    with tempfile.TemporaryDirectory(dir=Path(destination).resolve().parent) as temp:
        try:
            run("download","-p",project,"-n",name,"-o",temp,timeout=180)
            files = list(Path(temp).rglob("*.mp4"))
            if len(files)!=1 or files[0].is_symlink() or not files[0].resolve().is_relative_to(Path(temp).resolve()):
                raise ValueError()
            media.inspect_clip(str(files[0]))
            publish(files[0],destination)
        except (RuntimeError, ValueError, OSError):
            raise RuntimeError(f"尚未取回 {name} 的唯一 MP4。请核对画布节点、生成进度及登录后再取回，不会重建或重拍。") from None
