"""Download only the optional local writer. No tokens or cloud compute required."""
import argparse
import hashlib
import os
from pathlib import Path
import shutil
import platform
import tempfile
import time
import zipfile

import requests

from local_files import publish

ROOT = Path(__file__).resolve().parent
DEST = ROOT / ".local" / "writer"
MODEL = "Qwen3-4B-Instruct-2507-Q4_K_M.gguf"
MODEL_SHA = "3605803b982cb64aead44f6c1b2ae36e3acdb41d8e46c8a94c6533bc4c67e597"
MODEL_SIZE = 2497281120
REPO = "unsloth/Qwen3-4B-Instruct-2507-GGUF"
MODEL_URLS = [
    f"https://modelscope.cn/models/{REPO}/resolve/master/{MODEL}",
    f"https://huggingface.co/{REPO}/resolve/main/{MODEL}",
]


def sha256(path):
    dig = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(2**20), b""):
            dig.update(chunk)
    return dig.hexdigest()


def download(urls, path, digest, expected, *, progress=None):
    def report(phase, n):
        if progress:
            progress(path.name, phase, n, expected)

    path.parent.mkdir(exist_ok=True, parents=True)
    if path.exists():
        report("checking", expected)
        if sha256(path) == digest:
            print(path.name, "already verified", flush=True)
            return path
        raise ValueError(f"已有文件 {path.name} 校验失败，已保留原文件。请检查 .local/writer。")
    tmp = path.with_suffix(path.suffix + ".part")
    for i in range(len(urls) * 4):
        offset = tmp.stat().st_size if tmp.exists() else 0
        if offset == expected:
            break
        if offset > expected:
            raise ValueError(f"{tmp.name} 大小异常，请检查 .local/writer。")
        url = urls[i % len(urls)]
        report("downloading" if not i else "retrying", offset)
        print(f"{path.name} {offset/2**20:.1f} MiB, source {url.split('/')[2]}", flush=True)
        try:
            headers = {"Range": f"bytes={offset}-"} if offset else {}
            with requests.get(url, headers=headers, stream=True, timeout=(12, 55)) as r:
                r.raise_for_status()
                if r.status_code == 206:
                    span = r.headers.get("Content-Range", "")
                    if not span.startswith(f"bytes {offset}-") or not span.endswith(f"/{expected}"):
                        raise ValueError("Unexpected Content-Range")
                else:
                    if r.status_code != 200 or int(r.headers.get("Content-Length", expected)) != expected:
                        raise ValueError("Download length differs from release")
                    offset = 0
                last = time.monotonic()
                with tmp.open("ab" if offset else "wb") as f:
                    for chunk in r.iter_content(1024*1024):
                        if f.tell()+len(chunk) > expected:
                            raise ValueError("Unexpected length")
                        f.write(chunk)
                        report("downloading", f.tell())
                        if time.monotonic()-last > 15:
                            print(f"{path.name} {f.tell()/expected:.1%}", flush=True)
                            last = time.monotonic()
            if tmp.stat().st_size == expected:
                break
        except (requests.RequestException, ValueError) as exc:
            print(type(exc).__name__, "retrying", flush=True)
            time.sleep(2)
    if not tmp.exists() or tmp.stat().st_size != expected:
        raise RuntimeError("下载中断，已保留下载进度。请检查网络后继续。")
    report("checking", expected)
    if sha256(tmp) != digest:
        bad = tmp.with_name(tmp.name + f".invalid-{time.time_ns()}")
        publish(tmp, bad)
        raise ValueError("SHA-256 校验失败。已隔离异常文件，未启用，请重新下载。")
    report("verified", expected)
    publish(tmp, path)
    print("SHA-256 verified", path.name, flush=True)
    return path


def install_model(*, progress=None):
    return download(MODEL_URLS, DEST / MODEL, MODEL_SHA, MODEL_SIZE, progress=progress)


BUILD = "b13418"
PACKAGES = {
    "vulkan": ("a11727d76da7202156f9f06b46a06b043d09c6071465c590301c45f25cb8ea0a", 30913214),
    "cpu": ("04e64b1c07fb7ef70a332fcb6ed44accbc444ef56600b3b4046cfdbf870d36b9", 27602208),
}


def supported():
    return os.name == "nt" and platform.machine().lower() in ("amd64", "x86_64")


def archive_name(flavor):
    return f"llama-{BUILD}-bin-win-{flavor}-x64.zip"


def install_binary(flavor, *, progress=None):
    if not supported():
        raise RuntimeError("Use an existing llama-server via TSSL_WRITER_BIN, or an OpenAI-compatible endpoint.")
    name = archive_name(flavor)
    url = "https://github.com/ggml-org/llama.cpp/releases/download/" + BUILD + "/" + name
    package = download([url], DEST/name, *PACKAGES[flavor], progress=progress)
    folder = DEST / f"{BUILD}-{flavor}"
    if progress:
        progress(name, "extracting", PACKAGES[flavor][1], PACKAGES[flavor][1])
    with zipfile.ZipFile(package) as archive, tempfile.TemporaryDirectory(dir=DEST) as temp:
        staged = Path(temp)
        for member in archive.infolist():
            file = Path(member.filename)
            if file.suffix.lower() != ".dll" and file.name not in ("llama-server.exe", "LICENSE"):
                continue
            with archive.open(member) as src, (staged / file.name).open("wb") as target:
                shutil.copyfileobj(src, target)
        if not (staged/"llama-server.exe").is_file():
            raise ValueError("安装包缺少 llama-server.exe")
        folder.mkdir(exist_ok=True)
        for file in sorted(staged.iterdir(), key=lambda f: f.name == "llama-server.exe"):
            dest = folder / file.name
            if not dest.exists() or sha256(file) != sha256(dest):
                publish(file, dest)
    print("Installed", folder)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--engine", choices=["vulkan", "cpu", "model"], default="cpu")
    parser.add_argument("--engine-only", action="store_true")
    args = parser.parse_args()
    if args.engine != "model":
        install_binary(args.engine)
    if not args.engine_only:
        install_model()
