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
from temp_media import InlineImage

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
# Local memory/request budget only, not a claim about the upstream size limit.
MAX_INLINE_BYTES = 24 * 1024**2
LOCAL_UPLOADS = ("hosted_direct", "hosted_s3", "hosted_temp")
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
    return {"configured": bool(_env("TOKEN")), "rates": RATES, "limit_fen": _limit(), "temporary": True, "inline": True,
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
    if req.video_backend == "hosted_direct" and not n_images:
        raise ValueError("直传需要本机图片，纯文字请选普通托管")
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
        if not expected:
            raise ValueError("当前方式不接收额外的图片链接")
        raise ValueError(f"请按图号填写 {expected} 个已有的 HTTPS 图片链接，或选择直接传给 AutoDL")
    for url in urls:
        validate_url(url)


def check_prompt(script, workflow):
    limit = 15000 if workflow in LARGE.values() else 20000
    if not script.strip() or len(script) > limit:
        raise ValueError(f"托管提示词需在 1 至 {limit} 字符内，请精简后再试")


def check_inline_size(images):
    size = sum(map(len, images))
    if size > MAX_INLINE_BYTES:
        raise ValueError(f"图片编码后合计超过本机直传上限 {MAX_INLINE_BYTES/1024**2:g} MiB，请缩小图片。本段未提交。")
    return size


def payload(plan, script, duration, images, seed):
    check_prompt(script, plan["workflow"])
    if (not 1 <= duration <= 15 or len(images) > plan["slots"]
            or bool(images) != (plan["workflow"] != TEXT)):
        raise ValueError("托管工作流与分段时长或图片数不匹配")
    # Raw strings, including user-supplied data: URLs, still go through HTTPS validation.
    if any(isinstance(img, InlineImage) for img in images):
        if not all(isinstance(img, InlineImage) for img in images):
            raise ValueError("直传图片不能与外部链接混用")
        check_inline_size(images)
    else:
        for url in images:
            validate_url(url)
    return {"prompt": script, "duration": duration, "resolution": plan["resolution"],
            **({"mode": "高质模式"} if plan["workflow"] == DETAIL else {}),
            "seed": seed % 2147483647, **{f"ref_image_{i}": img for i,img in enumerate(images)}}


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


_REJECTIONS = {
    400: "请核对图片和生成参数", 401: "请重新核对托管令牌",
    402: "请核对账户可用余额", 403: "请核对令牌的 ComfyUI 分组及权限",
    413: "请求体过大，请减小图片", 422: "请核对图片格式和生成参数",
    429: "请求过于频繁，请先核对限流和调用日志",
}


def _response_hint(result):
    """Classify upstream failures locally. Never echo a response, URL, credential or prompt."""
    if not isinstance(result, dict):
        return "返回结构异常"
    data = result.get("data")
    fields = [result.get(k) for k in ("code", "msg", "message", "error")]
    if isinstance(data, dict):
        fields.append(data.get("message"))
    context = " ".join(v[:512] for v in fields if isinstance(v, str)).lower()
    context = re.sub(r"(?:https?://|data:)\S+", "", context)
    for pattern, label in (
        ("余额|欠费|insufficient|balance|quota", "平台提示余额或配额问题"),
        ("鉴权|令牌|权限|unauthorized|token|forbidden", "平台提示令牌或权限问题"),
        ("限流|频繁|too many requests|rate.limit", "平台提示请求过于频繁"),
        ("图片|下载|ref_image|base64|image|download", "平台提示图片格式或读取问题"),
        ("参数|parameter|invalid.argument", "平台提示参数问题"),
    ):
        if re.search(pattern, context):
            return label
    return "平台未返回标准成功回执"


def _uncertain(sending, reason):
    if sending:
        raise SubmissionUnknown(f"托管提交回执不明（{reason}）。已停止，请核对 AutoDL 调用日志，勿重复提交") from None
    raise RuntimeError(f"托管查询暂时失败（{reason}），保留原任务编号，请稍后续接") from None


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
                if r.status_code in _REJECTIONS:
                    raise GenerationFailed(f"托管接口拒绝请求（HTTP {r.status_code}），{_REJECTIONS[r.status_code]}")
                if r.status_code != 200:
                    _uncertain(sending, f"HTTP {r.status_code}")
                try:
                    result = r.json()
                except ValueError:
                    _uncertain(sending, "HTTP 200，响应不是有效 JSON")
                data = result.get("data") if isinstance(result, dict) else None
                if not isinstance(data, dict) or str(result.get("code")).lower() != "success":
                    _uncertain(sending, "HTTP 200，" + _response_hint(result))
                return data
    except requests.exceptions.ConnectTimeout:
        _uncertain(sending, "连接超时")
    except requests.Timeout:
        _uncertain(sending, "等待响应超时")
    except requests.exceptions.SSLError:
        _uncertain(sending, "HTTPS 证书或握手错误")
    except requests.ConnectionError:
        _uncertain(sending, "网络连接中断")
    except (requests.RequestException, ValueError):
        _uncertain(sending, "请求或响应异常")


def submit(workflow, body):
    if workflow not in (TEXT, U24, TWO_K, FULL_HD, DETAIL):
        raise ValueError("未知托管工作流")
    data = _request(workflow, body)
    task = data.get("task_id")
    if not isinstance(task, str) or not ID.fullmatch(task):
        _uncertain(True, "HTTP 200，缺少有效任务号")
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
