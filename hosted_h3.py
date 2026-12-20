"""AutoDL.Art hosted H3. No instance credentials, graphs or power operations."""
import hashlib
import importlib.util
import ipaddress
import os
import re
import socket
import time
import uuid
from decimal import Decimal, InvalidOperation
from pathlib import Path
from urllib.parse import urlsplit

import requests

import config
from local_files import publish
from module3_生成 import GenerationFailed, SubmissionUnknown

ROOT = "https://autodl.art/api/v1/comfyui/comfyui_workflow"
TEXT = "minimax_h3_lightx2v_no_pic"
U24 = "minimax_h3_zm_u24"
TWO_K = "minimax_h3_adl_int8_2k"
FULL_HD = "minimax_h3_adl_int8_1080p"
DETAIL = "minimax_h3_802"
LARGE = {"hd": FULL_HD, "high": TWO_K}
# Resolution, off-peak and peak estimates in fen per generated second.
RATES = {"draft": ("480p", 3, 4), "standard": ("768p", 4, 5),
         "detail": ("1088p", 5, 6),
         "hd": ("1080p", 13, 13), "high": ("1440p", 18, 18)}
STORAGE = ("ENDPOINT", "REGION", "BUCKET", "ACCESS_KEY", "SECRET_KEY")
ID = re.compile(r"[A-Za-z0-9_-]{8,128}")
MAX_DOWNLOAD = 1024**3
_file_values = {}


def _env(key):
    name = "TSSL_HOSTED_" + key
    return _file_values.get(name, os.getenv(name, "")).strip()


def reload_settings():
    """Replace just the hosted settings snapshot, keeping process overrides and other services intact."""
    global _file_values
    try:
        values = config.read_dotenv(config.ENV_FILE)
    except FileNotFoundError:
        values = {}
    except (OSError, UnicodeError):
        raise ValueError("无法读取本机 .env，请核对读取权限和 UTF-8 编码") from None
    names = {"TSSL_HOSTED_TOKEN", "TSSL_HOSTED_MAX_YUAN", *("TSSL_HOSTED_S3_"+k for k in STORAGE)}
    _file_values = {name: values.get(name, "") for name in names - config.HOSTED_ENV_KEYS}
    return capabilities()


def _limit():
    try:
        value = Decimal(_env("MAX_YUAN") or "3")
        if value.is_finite() and 0 <= value <= 10000 and value * 100 == int(value * 100):
            return int(value * 100)
    except (InvalidOperation, ValueError):
        pass
    return 0  # Invalid or zero disables new paid submissions, never existing downloads.


def capabilities():
    return {"configured": bool(_env("TOKEN")), "rates": RATES, "limit_fen": _limit(), "temporary": True,
            "storage": all(_env("S3_"+k) for k in STORAGE) and importlib.util.find_spec("boto3") is not None}


def validate_url(url, *, download=False):
    # The backend never fetches user-entered reference URLs. Only service results are fetched.
    try:
        u = urlsplit(url)
        host = (u.hostname or "").lower().rstrip(".")
        if (u.scheme != "https" or not host or u.username is not None or u.password is not None
                or u.fragment or u.port not in (None, 443) or len(url) > 8192 or "\\" in url
                or re.search(r"[\s\x00-\x1f\x7f]", url) or "." not in host or
                host.endswith((".local", ".localhost", ".internal")) or
                not re.fullmatch(r"[a-z0-9.-]+", host) or host.rsplit(".", 1)[-1].isdigit()):
            raise ValueError()
        if download:
            addrs = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
            if not addrs or not all(ipaddress.ip_address(a[4][0]).is_global for a in addrs):
                raise ValueError()
    except (ValueError, OSError):
        raise ValueError("请核对素材或结果的公网 HTTPS 链接，不能使用本机、内网或带密码的地址") from None
    return url


def quote(req, durations, n_images):
    """Billable segments only. No model call or network access."""
    options = capabilities()
    if not options["configured"]:
        raise ValueError("请配置独立的 TSSL_HOSTED_TOKEN（ComfyUI 分组），再重新读取托管配置")
    if req.shutdown_after:
        raise ValueError("托管任务不操作实例，请关闭完成后关机选项")
    if not durations or any(type(n) is not int or not 1 <= n <= 15 for n in durations):
        raise ValueError("H3 托管每段限 1–15 秒，请拆段或缩短，原稿不会被截断")
    storage = req.video_backend == "hosted_s3"
    if storage and (not n_images or not options["storage"]):
        raise ValueError("自动传图需要本地参考图、私有 S3 配置及 boto3")
    if req.video_backend == "hosted_temp" and not n_images:
        raise ValueError("临时传图需要本机图片，纯文字请选普通托管")
    if req.quality in LARGE and (not n_images or req.aspect_ratio == "1:1"):
        raise ValueError("1080p 和 2K 托管需要 1–7 张图，只支持横屏或竖屏")
    if req.quality == "detail" and (not n_images or req.aspect_ratio == "1:1"):
        raise ValueError("画质增强需要 1–9 张图，只支持横屏或竖屏")
    workflow = LARGE.get(req.quality, U24 if n_images else TEXT)
    if req.quality == "detail":
        workflow = DETAIL
    slots = 7 if req.quality in LARGE else 9
    if n_images > slots:
        raise ValueError(f"当前托管工作流最多使用 {slots} 张图片")
    res, low, high = RATES[req.quality]
    seconds = sum(durations)
    if seconds * high > options["limit_fen"]:
        raise ValueError(f"高峰估价 ¥{seconds*high/100:.2f} 超出单次提交上限 ¥{options['limit_fen']/100:.2f}，请调整时长、画质或 TSSL_HOSTED_MAX_YUAN")
    resolution = res+{"9:16":"竖", "16:9":"横", "1:1":"(1:1)"}[req.aspect_ratio]
    if workflow == DETAIL:
        resolution += "(1088*1920)" if req.aspect_ratio == "9:16" else "(1920*1088)"
    return {"workflow": workflow, "resolution": resolution,
            "seconds": seconds, "low_fen": seconds*low, "high_fen": seconds*high, "slots": slots}


def validate_links(urls, expected):
    if len(urls) != expected:
        raise ValueError(f"请按图号填写 {expected} 个已有的 HTTPS 图片链接，或选择私有存储自动传图")
    for url in urls:
        validate_url(url)


def check_prompt(script, workflow):
    limit = 15000 if workflow in LARGE.values() else 20000
    if not script.strip() or len(script) > limit:
        raise ValueError(f"托管提示词需在 1 至 {limit} 字符内，请精简后再试")


def payload(plan, script, duration, images, seed):
    check_prompt(script, plan["workflow"])
    if (not 1 <= duration <= 15 or len(images) > plan["slots"]
            or bool(images) != (plan["workflow"] != TEXT)):
        raise ValueError("托管工作流与分段时长或图片数不匹配")
    return {"prompt": script, "duration": duration, "resolution": plan["resolution"],
            **({"mode": "高质模式"} if plan["workflow"] == DETAIL else {}),
            "seed": seed % 2147483647, **{f"ref_image_{i}": validate_url(url) for i,url in enumerate(images)}}


class PrivateMedia:
    """Optional private S3-compatible storage, short-lived reads only. Use a lifecycle rule."""
    def __init__(self):
        import boto3
        from botocore.config import Config
        self.bucket = _env("S3_BUCKET")
        endpoint = validate_url(_env("S3_ENDPOINT"))
        if urlsplit(endpoint).query or urlsplit(endpoint).path not in ("", "/"):
            raise ValueError("请为私有 S3 填写 HTTPS 服务根地址")
        try:
            self.client = boto3.client("s3", endpoint_url=endpoint, region_name=_env("S3_REGION"),
                aws_access_key_id=_env("S3_ACCESS_KEY"), aws_secret_access_key=_env("S3_SECRET_KEY"),
                config=Config(signature_version="s3v4", connect_timeout=8, read_timeout=45,
                              retries={"max_attempts": 1}, s3={"addressing_style":"path"}))
        except Exception:
            raise ValueError("私有 S3 初始化失败，请检查托管存储配置") from None

    def stage(self, filename, expected_hash=None):
        path = Path(filename)
        mime = {".jpg":"image/jpeg", ".jpeg":"image/jpeg", ".png":"image/png", ".webp":"image/webp"}
        ext = path.suffix.lower()
        if ext not in mime or path.is_symlink() or not path.is_file() or path.stat().st_size > 32*1024**2:
            raise ValueError("自动传图仅接受 32 MB 内的 JPG、PNG 或 WebP 文件")
        data = path.read_bytes()
        if expected_hash and hashlib.sha256(data).hexdigest() != expected_hash:
            raise ValueError("参考图已变更，未提交")
        key = "tiansuluo-temp/" + uuid.uuid4().hex + ext
        try:
            self.client.put_object(Bucket=self.bucket, Key=key, Body=data, ContentType=mime[ext])
        except Exception:
            raise RuntimeError("临时素材上传失败，请检查自有存储权限和网络") from None
        return key

    def link(self, key):
        try:
            url = self.client.generate_presigned_url("get_object", Params={"Bucket":self.bucket, "Key":key},
                                                     ExpiresIn=3600)
        except Exception:
            raise RuntimeError("临时素材签名失败，请检查存储配置") from None
        return validate_url(url)


def _session():
    s = requests.Session()
    s.trust_env = False  # no ambient .netrc credentials or proxies
    return s


def _request(path, body=None):
    token = _env("TOKEN")
    if not token:
        raise ValueError("托管令牌未配置")
    sending = body is not None
    try:
        with _session() as s:
            with s.request("POST" if sending else "GET", ROOT + "/" + path,
                           headers={"Authorization":token}, json=body, allow_redirects=False,
                           timeout=(10, 60)) as r:
                if r.status_code in (400,401,402,403,413,422,429):
                    raise GenerationFailed(f"托管接口拒绝请求（HTTP {r.status_code}），请核对令牌分组、余额、频率及参数")
                if r.status_code != 200:
                    raise ValueError()
                result = r.json()
                data = result.get("data") if isinstance(result, dict) else None
                if str(result.get("code")).lower() != "success" or not isinstance(data, dict):
                    raise ValueError()
                return data
    except (requests.RequestException, ValueError, AttributeError):
        if sending:
            raise SubmissionUnknown("托管提交回执不明，已停止。请在 AutoDL 调用日志核对任务编号，勿重复提交") from None
        raise RuntimeError("托管查询暂时失败，保留原任务编号，请稍后续接") from None


def submit(workflow, body):
    if workflow not in (TEXT, U24, TWO_K, FULL_HD, DETAIL):
        raise ValueError("未知托管工作流")
    data = _request(workflow, body)
    task = data.get("task_id")
    if not isinstance(task, str) or not ID.fullmatch(task):
        raise SubmissionUnknown("托管回执缺少有效任务号，请核对调用日志，勿重复提交")
    return task


def query(task):
    if not ID.fullmatch(task):
        raise ValueError("托管任务编号无效")
    data = _request("result/"+task)
    if data.get("task_id") != task:
        raise RuntimeError("返回编号不一致，已停止下载，请核对原任务")
    return data


def _download(url, destination):
    # Never forward the AutoDL credential to signed media/CDN URLs.
    validate_url(url, download=True)
    tmp = Path(str(destination)+".part")
    try:
        with _session() as s, s.get(url, stream=True, timeout=(10,90), allow_redirects=False) as r:
            if r.status_code != 200:
                raise ValueError()
            size = int(r.headers.get("Content-Length", 0))
            if size > MAX_DOWNLOAD:
                raise ValueError()
            count = 0
            with tmp.open("wb") as out:
                for part in r.iter_content(256*1024):
                    count += len(part)
                    if count > MAX_DOWNLOAD:
                        raise ValueError()
                    out.write(part)
            with tmp.open("rb") as f:
                if not count or (size and count != size) or f.read(8)[4:] != b"ftyp":
                    raise ValueError()
            publish(tmp, destination)
    except (ValueError, requests.RequestException):
        raise RuntimeError("托管视频下载失败或文件不完整，请在 24 小时内续接原编号") from None
    finally:
        tmp.unlink(missing_ok=True)


def retrieve(task, destination, progress):
    stop = time.monotonic()+config.POLL_TIMEOUT_SEC
    failures = 0
    while True:
        try:
            data = query(task)
            failures = 0
        except GenerationFailed:
            raise RuntimeError("原任务暂时无法查询，请核对托管令牌及权限后续接") from None
        except RuntimeError:
            failures += 1
            if failures >= 3:
                raise
            data = {"status":"retry"}
        state = str(data.get("status")).lower()
        if state in ("success","completed"):
            rows = data.get("results") or []
            url = next((v.get("url") for v in rows if isinstance(v,dict) and
                        (v.get("type") == "video" or v.get("file_type") == "mp4") and v.get("url")), None)
            if not isinstance(url,str):
                raise RuntimeError("托管未返回视频地址，请核对结果后续接")
            progress("正在下载")
            _download(url, destination)
            return
        if state in ("failed","cancelled","canceled"):
            raise GenerationFailed("托管任务失败或取消，请在 AutoDL 调用日志核对原因及费用")
        label = {"queued":"排队中", "running":"生成中", "retry":"重新查询中"}.get(state)
        if not label or time.monotonic() >= stop:
            raise TimeoutError("托管状态未知或等待超时，请在 24 小时内续接原任务，勿重复提交")
        progress(label)
        time.sleep(config.POLL_INTERVAL_SEC)
