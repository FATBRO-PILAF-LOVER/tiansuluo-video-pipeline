"""Prepare local references for AutoDL or explicitly approved public staging."""
import base64
import hashlib
from html.parser import HTMLParser
import re
import subprocess
import time
import uuid
from pathlib import Path

import requests
import module4_拼接 as media

HOST = "https://tmpfiles.org"
TTL = 3600
MAX_BYTES = 32 * 1024**2


def clean_png(filename, expected_hash=None):
    """Read only the selected local still. Re-encode without EXIF, names or private metadata."""
    path = Path(filename)
    if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_BYTES:
        raise ValueError("传图仅支持 32 MB 内的本机图片")
    data = path.read_bytes()
    if expected_hash and hashlib.sha256(data).hexdigest() != expected_hash:
        raise ValueError("参考图已变更，未提交")
    codec = {".png":"png", ".jpg":"mjpeg", ".jpeg":"mjpeg", ".webp":"webp", ".bmp":"bmp"}.get(path.suffix.lower())
    if not codec:
        raise ValueError("不支持的参考图格式")
    command = [media._ffmpeg_path(), "-nostdin", "-loglevel", "error", "-xerror",
               "-protocol_whitelist", "pipe", "-f", "image2pipe", "-c:v", codec, "-max_pixels", "33554432",
               "-i", "pipe:0", "-map_metadata", "-1", "-frames:v", "1", "-an",
               "-c:v", "png", "-f", "image2pipe", "pipe:1"]
    try:
        png = subprocess.run(command, input=data, capture_output=True, timeout=35, check=True).stdout
    except (subprocess.SubprocessError, OSError):
        raise ValueError("参考图解码失败，未上传此图。请检查图片格式和尺寸") from None
    if not png.startswith(b"\x89PNG\r\n\x1a\n") or len(png) > MAX_BYTES:
        raise ValueError("图片转存失败或超出 32 MB，请减小图片")
    return png


class InlineImage(str):
    """Created locally from decoded pixels only. Never persist the encoded value."""
    def __repr__(self):
        return "<AutoDL inline PNG>"


class DirectMedia:
    """No network here. The only transfer is the normal workflow submission."""
    def stage(self, filename, expected_hash=None):
        png = clean_png(filename, expected_hash)
        return InlineImage("data:image/png;base64," + base64.b64encode(png).decode("ascii"))

    @staticmethod
    def link(key):
        return key


def _session():
    s = requests.Session()
    s.trust_env = False
    # Preserve configured network routing, without importing .netrc or session cookies.
    s.proxies.update(requests.utils.get_environ_proxies(HOST))
    return s


def _post_png(png, seconds=TTL):
    name = uuid.uuid4().hex + ".png"
    with _session() as client:
        with client.post(HOST + "/api/v1/upload", data={"expire": str(seconds)},
                         files={"file": (name, png, "image/png")}, allow_redirects=False, timeout=(10, 60)) as r:
            if r.status_code not in (200, 201):
                raise ValueError(f"临时传图被拒绝（HTTP {r.status_code}）")
            result = r.json()
    url = result["data"]["url"]
    match = re.fullmatch(r"https?://tmpfiles\.org/(?:dl/)?([a-zA-Z0-9_-]{1,64})/" + re.escape(name), url)
    if result["status"] != "success" or not match:
        raise ValueError("临时传图回执不符合预期")
    return HOST + "/" + match[1] + "/" + name


class _Download(HTMLParser):
    def __init__(self, landing):
        super().__init__()
        self.url = None
        # Only accept the host's own download link for this exact random filename and id.
        self.pattern = re.compile(r"/dl/[A-Za-z0-9_.=-]{1,256}" + re.escape(landing[len(HOST):]) +
                                  r"(?:\?[a-zA-Z0-9_&=.+%-]{1,256})?")

    def handle_starttag(self, tag, attrs):
        href = (dict(attrs).get("href") or "").removeprefix(HOST)
        if tag == "a" and self.pattern.fullmatch(href):
            self.url = HOST + href


def _download_url(landing):
    with _session() as client:
        with client.get(landing, timeout=(10, 20), allow_redirects=False) as r:
            if r.status_code != 200 or len(r.content) > 512*1024:
                raise ValueError("无法读取临时文件页")
            parser = _Download(landing)
            parser.feed(r.text)
            if not parser.url:
                raise ValueError("临时文件页缺少有效的下载链接")
            return parser.url


def _verify(url, png):
    with _session() as client:
        with client.get(url, allow_redirects=False, timeout=(10, 35), stream=True) as r:
            if r.status_code != 200:
                raise ValueError(f"临时直链不可读（HTTP {r.status_code}）")
            n = 0
            for chunk in r.iter_content(256*1024):
                if png[n:n+len(chunk)] != chunk:
                    raise ValueError("临时直链返回的图片不一致")
                n += len(chunk)
            if n != len(png):
                raise ValueError("临时图片不完整")


class TemporaryMedia:
    def stage(self, filename, expected_hash=None):
        png = clean_png(filename, expected_hash)
        start = time.monotonic()
        try:
            landing = _post_png(png)
        except (requests.RequestException, ValueError, KeyError, TypeError):
            raise RuntimeError("临时传图或直链核验失败，未提交本段。可改用私有存储或图片链接。已传图片仍按申请时限过期。") from None
        return landing, start, png

    def link(self, key):
        landing, start, png = key
        if time.monotonic() - start > TTL - 600:
            raise ValueError("临时图片即将过期，请核对已完成段落，再确认续拍")
        try:
            url = _download_url(landing)
            _verify(url, png)
            return url
        except (requests.RequestException, ValueError):
            raise RuntimeError("临时图片直链核验失败，未提交本段。请稍后重试或选择私有存储。") from None
