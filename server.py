# -*- coding: utf-8 -*-
"""天素罗视频流水线 — Web 后端服务（FastAPI）

职责：
1. 提供 REST 接口：开关机、查状态、提交生成、查进度、下载成片
2. 看门狗（watchdog）：前端定时心跳，心跳超时自动关机（防忘关机扣钱）
3. 串联完整流水线：主题 → 编剧 → 上传参考图 → 提交生成 → 下载成片

启动：.venv/Scripts/python.exe -m uvicorn server:app --host 127.0.0.1 --port 8000
前端：浏览器打开 http://127.0.0.1:8000/ （由本服务托管 static/index.html）
"""

import os
import re
import requests
import time
import threading
import tempfile
import uuid
import json
from pathlib import Path
from typing import Literal
from contextlib import asynccontextmanager
from concurrent.futures import Future

from fastapi import FastAPI, HTTPException, UploadFile, File, Form
from fastapi.responses import FileResponse, JSONResponse
from starlette.middleware.trustedhost import TrustedHostMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, StrictBool, StrictInt, SecretStr

import config
import cast
from local_files import save_json
import writer
import storyboard
import story_timing
from writer_install import WriterInstaller
import workflow_profiles as profiles
import hashlib
import secrets
import autodl_control as ac
import module1_编剧 as m1
import module2_提示词转换 as m2
import module3_生成 as m3
import module4_拼接 as module4
import hosted_h3 as hosted
import libtv
from live_progress import Progress
from temp_media import DirectMedia, TemporaryMedia, clean_png
import character_lib as clib

@asynccontextmanager
async def lifespan(app):
    config.ensure_dirs()
    _restore_jobs()
    watchdog.start()
    try:
        yield
    finally:
        watchdog.stop()
        writer.shutdown_local()


app = FastAPI(title="天素罗视频流水线", version="2.0.0-rc.8-dev.6", lifespan=lifespan)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=[
    host.strip() for host in os.getenv("TSSL_ALLOWED_HOSTS", "127.0.0.1,localhost").split(",")
    if host.strip()
])


@app.middleware("http")
async def same_origin(request, call_next):
    # Browser forms can send POST to localhost without reading the response. Reject foreign origins.
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        origin = request.headers.get("origin")
        if ((origin and origin.lower() != f"{request.url.scheme}://{request.headers.get('host', '')}".lower())
                or request.headers.get("sec-fetch-site") == "cross-site"):
            return JSONResponse({"detail": "请从工作台同一地址发起请求"}, status_code=403)
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "SAMEORIGIN"
    response.headers["Referrer-Policy"] = "same-origin"
    if request.url.path == "/" or request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "private, no-store"
    return response


# 单进程运行。启动选择串行，关机与登记新任务互斥。
_selection = threading.Lock()
_writer = threading.Lock()
_installer = WriterInstaller()
_postproduction = threading.Lock()
_jobs_lock = threading.RLock()
_jobs = {}
_progress = Progress()
_active_instance_uuid = None
_owned = False
_pending = False
_closing: Literal["shutting_down", "shutdown_unconfirmed"] | None = None


class ShutdownUnconfirmed(RuntimeError):
    """The power-off may already have taken effect. Only a status read is safe."""


def _remember_start(uid, confirmed):
    global _active_instance_uuid, _owned, _pending, _closing
    _active_instance_uuid, _owned, _pending, _closing = uid, confirmed, not confirmed, None


def _select(allow_start=True, on_target=None, on_wait=None):
    global _active_instance_uuid, _owned, _pending, _closing
    if config.COMFYUI_BASE_URL:
        return {"uuid": "direct", "comfyui_url": config.COMFYUI_BASE_URL, "started_here": False}
    with _selection:
        client = ac.AutoDLClient()
        uid = _active_instance_uuid
        if uid:
            status = client.get_status(uid)
            if status not in ac.INACTIVE:
                if _closing:
                    raise RuntimeError("上次关机尚未确认，请稍后刷新")
                if _pending and status != "running":
                    raise RuntimeError("上次开机结果待确认，请检查控制台")
                url = client.wait_ready(uid, timeout=600, on_wait=on_wait)
                _pending = False
                return {"uuid": uid, "comfyui_url": url, "started_here": _owned}
            if _pending or _protected(uid):
                raise RuntimeError("上次开机或任务未确认，暂停自动开机，请检查控制台")
            _active_instance_uuid, _owned, _closing = None, False, None
        def remember(uid, confirmed):
            _remember_start(uid, confirmed)
            if on_target:
                on_target(uid, confirmed)
        result = client.pick_available_instance(allow_start=allow_start, on_start=remember, on_wait=on_wait)
        _active_instance_uuid = result["uuid"]
        _owned = result["started_here"]
        return result


def _protected(uid):
    with _jobs_lock:
        return any(j.get("instance_uuid") == uid and not j.get("released")
                   and j["status"] in ("paused", "unknown")
                   for j in _jobs.values())


class Watchdog:
    """心跳看门狗：前端定期报到，超时未报到则自动关机。

    机制：
    - 前端每 HEARTBEAT_INTERVAL 秒调一次 /api/heartbeat
    - 本类记录最近一次心跳时间
    - 后台线程每隔数秒检查：若距上次心跳超过 TIMEOUT，则自动关机
    - 用户在页面上"手动开机/生成"会刷新心跳；关闭页面后心跳停止，自动关机
    """

    HEARTBEAT_INTERVAL = 15      # 前端每 15 秒心跳一次
    TIMEOUT = 60                 # 60 秒无心跳视为"用户已离开"
    CHECK_INTERVAL = 10          # 后台每 10 秒检查一次

    def __init__(self):
        self._last_beat = 0.0
        self._enabled = True      # 是否启用自动关机
        self._active_jobs = 0
        self._thread = None
        self._stop = threading.Event()
        self._lock = threading.RLock()

    def beat(self):
        """记录一次心跳（前端调用）。"""
        with self._lock:
            self._last_beat = time.monotonic()

    def start(self):
        """启动后台检查线程。"""
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def set_enabled(self, enabled: bool):
        with self._lock:
            self._enabled = enabled

    def job_started(self):
        """保持实例在后台生成任务期间不被空闲看门狗关机。"""
        with self._lock:
            self._active_jobs += 1
            self._last_beat = time.monotonic()

    def job_finished(self):
        with self._lock:
            self._active_jobs = max(0, self._active_jobs - 1)
            self._last_beat = time.monotonic()

    def idle_seconds(self) -> float:
        """距上次心跳已过去多少秒。"""
        if self._last_beat == 0:
            return 0.0
        return time.monotonic() - self._last_beat

    def shutdown(self, expected=None, *, automatic=False, acknowledge=False):
        global _active_instance_uuid, _owned, _pending, _closing
        with self._lock:
            uid = _active_instance_uuid
            if automatic and (not self._enabled or not _owned or self._active_jobs
                              or self.idle_seconds() <= self.TIMEOUT or _protected(uid)):
                return
            if self._active_jobs:
                raise ValueError("工作台有任务正在处理，暂不关机")
            if not uid or (not automatic and uid != expected):
                raise ValueError("工作台实例已变化，请刷新确认目标")
            if not _owned:
                raise ValueError("此实例并非本工作台确认启动，请在控制台管理")
            if _protected(uid) and not acknowledge:
                raise ValueError("存在待取回或提交结果未知的任务，请先核对")
            client = ac.AutoDLClient()
            state = client.get_status(uid)
            if state in ac.INACTIVE:
                _active_instance_uuid, _owned, _pending, _closing = None, False, False, None
                return {"status": "stopped", "instance_uuid": uid}
            if state != "running" or _closing:
                raise ValueError("实例状态变化中，请稍后刷新并确认")
            if not m3.ComfyUIClient(client.get_comfyui_url(uid)).queue_idle():
                raise ValueError("远端队列有任务或状态不明，暂不关机")
            # A lost response must not cause a future watchdog tick to shut down
            # a machine that somebody else has since started under the same UUID.
            _closing = "shutting_down"
            _owned = False
            try:
                client.power_off(uid)
            except Exception as exc:
                _closing = "shutdown_unconfirmed"
                raise ShutdownUnconfirmed("关机回执中断，已停止自动操作。请在 AutoDL 核对计费状态。") from exc
            if acknowledge:
                with _jobs_lock:
                    for jid, job in _jobs.items():
                        if job.get("instance_uuid") == uid and job["status"] in ("paused", "unknown"):
                            _save(jid, released=True)
            return {"status": "shutting_down", "instance_uuid": uid}

    def stop(self):
        self._stop.set()
        if self._thread:
            self._thread.join(2)

    def _loop(self):
        while not self._stop.wait(self.CHECK_INTERVAL):
            try:
                self.shutdown(automatic=True)
            except Exception as exc:
                print(f"[watchdog] 暂未关机，{type(exc).__name__}")


watchdog = Watchdog()


class Inputs(BaseModel):
    ref_images: list[dict] = Field(default_factory=list, max_length=config.REF_IMAGE_MAX)
    aspect_ratio: Literal["9:16", "16:9", "1:1"] = "9:16"


class VideoRequest(Inputs):
    video_backend: Literal["classic", "hosted", "hosted_direct", "hosted_s3", "hosted_temp", "libtv"] = "classic"
    libtv_project: str = Field(default="", max_length=128)
    libtv_model: str = Field(default=libtv.MODEL_KEY, max_length=64)
    confirm_libtv: bool = Field(default=False, strict=True, exclude=True)
    allow_public_upload: bool = Field(default=False, strict=True, exclude=True)
    # Temporary reference links are only passed to this worker, never serialized.
    hosted_urls: list[SecretStr] = Field(default_factory=list, exclude=True, max_length=9)
    request_id: str = Field(default="", pattern="^[a-f0-9]{32}$|^$")
    ref_audios: list = Field(default_factory=list)
    cast_id: str = ""
    quality: Literal["draft", "standard", "detail", "hd", "high"] = "standard"
    shutdown_after: bool = False
    exact_aspect: bool = True


class GenerateRequest(VideoRequest):
    theme: str = ""
    themes: list[str] = Field(default_factory=list)
    script: str = ""
    duration_sec: int | None = Field(default=None, ge=1, le=config.TOTAL_DURATION_MAX)


class StoryGenerateRequest(VideoRequest):
    long_story: StrictBool = False
    continuity: bool = True
    transition: Literal["auto", "motion", "frame", "cut"] = "frame"
    outline: str = ""
    story_title: str = ""
    segments: list[dict] = Field(default_factory=list, max_length=6)
    auto_plan: bool = False
    count: int = Field(4, ge=2, le=6)
    seconds: int = Field(5, ge=4, le=48)
    durations: list[StrictInt] = Field(default_factory=list, max_length=6)
    source_job_id: str = Field("", pattern="^[a-f0-9]{32}$|^$")
    reuse_count: int = Field(0, ge=0, le=5)
    cues: list[str] = Field(default_factory=list, max_length=6)


class ReferenceHints(Inputs):
    ref_image_count: int = Field(default=0, ge=0, le=config.REF_IMAGE_MAX)
    kinds: list[Literal["char", "env"]] = Field(default_factory=list, max_length=config.REF_IMAGE_MAX)


class OptimizeRequest(ReferenceHints):
    theme: str
    duration_sec: int | None = Field(default=None, ge=1, le=config.TOTAL_DURATION_MAX)


class StoryOptimizeRequest(ReferenceHints):
    long_story: StrictBool = False
    outline: str
    count: int = Field(3, ge=2, le=6)
    seconds: int = Field(6, ge=4, le=48)
    durations: list[StrictInt] = Field(default_factory=list, max_length=6)
    cues: list[str] = Field(default_factory=list, max_length=6)


def _get_autodl_client():
    """获取 AutoDL 客户端，token 无效时抛出友好错误。"""
    try:
        return ac.AutoDLClient()
    except RuntimeError as e:
        raise HTTPException(status_code=400, detail=str(e))


def _save_upload(file, destination, audio=False):
    size = file.size
    limit = 32 * 1024 * 1024
    if size is not None and size > limit:
        raise ValueError("单个文件最大 32 MB")
    data = file.file.read(limit + 1)
    if not data or len(data) > limit:
        raise ValueError("请上传有效文件，最大 32 MB")
    if not audio:
        signatures = {".png": b"\x89PNG\r\n\x1a\n", ".bmp": b"BM", ".jpg": b"\xff\xd8\xff",
                      ".jpeg": b"\xff\xd8\xff", ".webp": b"RIFF"}
        ext = Path(destination).suffix
        if (ext not in signatures or not data.startswith(signatures[ext])
                or (ext == ".webp" and data[8:12] != b"WEBP")):
            raise ValueError("文件内容与图片格式不符，请重新导出图片")
    with open(destination, "xb") as out:
        out.write(data)


_pool_lock = threading.Lock()
_pool_reads = {}


def _read_pool(initial):
    """Share identical, in-flight dashboard reads only. Never cache power decisions."""
    with _pool_lock:
        pending = _pool_reads.get(initial)
        if pending is None:
            _pool_reads[initial] = current = Future()
    if pending is not None:
        return pending.result()
    try:
        client = _get_autodl_client()
        targets = client.get_pool()
        statuses = ac.pool_statuses(client, targets)
        rows = [{"uuid": p["uuid"], "status": state, "priority": p.get("priority", 0),
                 "region": p.get("region", ""), "gpu_spec": p.get("gpu_spec", "")}
                for p, state in zip(targets, statuses, strict=True)]
        current.set_result(rows)
        return rows
    except Exception as exc:
        current.set_exception(exc)
        raise
    finally:
        with _pool_lock:
            _pool_reads.pop(initial, None)



# ============ 实例控制接口 ============
@app.get("/api/instance/status")
def instance_status():
    if config.COMFYUI_BASE_URL:
        return {"pool": [], "status": "direct", "owned": False, "busy": bool(watchdog._active_jobs)}
    if not ac.TOKEN:
        return {"pool": [], "status": "unconfigured", "owned": False, "busy": False}
    global _owned, _closing
    initial = (_active_instance_uuid, _owned, _pending, _closing)
    pool = _read_pool(initial)
    uid = _active_instance_uuid
    state = next((p["status"] for p in pool if p["uuid"] == uid), "unknown" if uid else "stopped")
    if uid and state in ac.INACTIVE:
        with watchdog._lock:
            if (not watchdog._active_jobs and uid == _active_instance_uuid and
                    initial == (_active_instance_uuid, _owned, _pending, _closing)):
                _owned, _closing = False, None
    if _closing and state not in ac.INACTIVE:
        state = _closing
    return {"pool": pool, "status": state, "any_running": any(p["status"] == "running" for p in pool),
            "instance_uuid": uid, "owned": _owned, "pending": _pending,
            "busy": bool(watchdog._active_jobs), "protected": bool(uid and _protected(uid))}


@app.post("/api/instance/power_on")
def instance_power_on(checked_stopped: str = ""):
    global _pending
    watchdog.job_started()
    try:
        if checked_stopped:
            with _selection:
                if (checked_stopped != _active_instance_uuid or not _pending or
                        ac.AutoDLClient().get_status(checked_stopped) not in ac.INACTIVE):
                    raise RuntimeError("实例状态已变化，请再次核对")
                _pending = False
        result = _select()
        return {"status": "running", "instance_uuid": result["uuid"], "owned": result["started_here"]}
    except Exception as e:
        raise HTTPException(502, _error(e)) from e
    finally:
        watchdog.job_finished()


@app.get("/api/instance/prices")
def instance_prices():
    """Read only when the user asks. Do not make a reservation or probe a service."""
    if config.COMFYUI_BASE_URL or not ac.TOKEN:
        raise HTTPException(400, "当前未通过工作台管理 AutoDL")
    client = _get_autodl_client()
    try:
        pool = client.get_pool()
        limit = ac.max_hourly()
    except Exception as exc:
        raise HTTPException(502, _error(exc)) from exc
    try:
        balance = client.balance()
    except (requests.RequestException, TypeError, KeyError, ValueError, RuntimeError):
        balance = None
    prices = []
    for p in pool[:10]:
        uid = p["uuid"]
        try:
            rate = client.hourly(uid)
        except (requests.RequestException, TypeError, KeyError, ValueError, RuntimeError):
            rate = None
        prices.append({"suffix": uid[-6:], "hourly": rate, "within_limit": rate is not None and rate <= limit})
    return {"balance": balance, "prices": prices, "more": len(pool) > len(prices), "limit": limit}


@app.post("/api/instance/power_off")
def instance_power_off(instance_uuid: str, acknowledge: bool = False):
    try:
        return watchdog.shutdown(instance_uuid, acknowledge=acknowledge)
    except ValueError as e:
        raise HTTPException(409, str(e)) from e
    except ShutdownUnconfirmed as e:
        raise HTTPException(502, str(e)) from e
    except Exception as e:
        raise HTTPException(502, "未确认关机，请检查控制台和远端队列") from e


@app.post("/api/heartbeat")
def heartbeat():
    """前端定时调用，维持"用户在线"状态，防止看门狗误关机。"""
    watchdog.beat()
    return {"ok": True, "idle": watchdog.idle_seconds()}


# ============ 角色仓库接口 ============
@app.get("/api/characters")
def list_characters():
    """列出所有角色。"""
    watchdog.beat()
    try:
        return {"characters": clib.list_characters()}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"读取角色仓库失败: {e}")


@app.post("/api/characters")
def create_character(name: str = Form(...), description: str = Form("")):
    """新建角色（名称 + 可选描述）。"""
    watchdog.beat()
    try:
        return clib.create_character(name, description)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"创建角色失败: {e}")


@app.put("/api/characters/{folder}")
def update_character(folder: str, name: str = Form(None), description: str = Form(None)):
    """更新角色名称/描述。"""
    watchdog.beat()
    try:
        return clib.update_character(folder, name, description)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"更新角色失败: {e}")


class AppearanceNote(BaseModel):
    detail: str = Field(max_length=400)
    sha256: str = Field(pattern="^[0-9a-f]{64}$")


def _appearance_entry(folder, filename):
    try:
        entries, _ = cast.prepare([dict(kind="char", folder=folder, image=filename)])
        return entries[0]
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.get("/api/characters/{folder}/appearance/{filename}")
def read_appearance(folder: str, filename: str):
    entry = _appearance_entry(folder, filename)
    try:
        return {"detail": cast.appearance(entry), "sha256": entry["sha256"]}
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.put("/api/characters/{folder}/appearance/{filename}")
def save_appearance(folder: str, filename: str, note: AppearanceNote):
    entry = _appearance_entry(folder, filename)
    if entry["sha256"] != note.sha256:
        raise HTTPException(409, "参考图已替换，请重新打开")
    try:
        save_json(cast.appearance_file(entry), {"detail": note.detail.strip()})
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except OSError as exc:
        raise HTTPException(507, "无法保存参考图细节") from exc
    return {"saved": True}


@app.delete("/api/characters/{folder}")
def delete_character(folder: str):
    """删除角色（整个子文件夹）。"""
    watchdog.beat()
    try:
        clib.delete_character(folder)
        return {"ok": True}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"删除角色失败: {e}")


@app.post("/api/characters/{folder}/image")
def upload_character_image(folder: str, file: UploadFile = File(...)):
    """给角色上传一张图，存到角色文件夹。"""
    watchdog.beat()
    try:
        full = clib.folder_path(folder)
        if not os.path.isdir(full):
            raise ValueError("角色不存在")
        # 校验扩展名
        ext = os.path.splitext(file.filename or "")[1].lower()
        if ext not in (".png", ".jpg", ".jpeg", ".webp", ".bmp"):
            raise ValueError("仅支持 png/jpg/jpeg/webp/bmp 图片")
        safe_name = f"{uuid.uuid4().hex}{ext}"
        dest = os.path.join(full, safe_name)
        _save_upload(file, dest)
        return {"filename": safe_name}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"上传图片失败: {e}")


@app.delete("/api/characters/{folder}/image/{filename}")
def delete_character_image(folder: str, filename: str):
    """删除角色里的某张图。"""
    watchdog.beat()
    try:
        clib.remove_image(folder, filename)
        return {"ok": True}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"删除图片失败: {e}")


@app.get("/api/characters/{folder}/image/{filename}")
def get_character_image(folder: str, filename: str):
    """预览角色图片。"""
    try:
        path = clib.get_image_path(folder, filename)
        return FileResponse(path)
    except Exception as e:
        raise HTTPException(status_code=404, detail=str(e))


# ============ 上传接口（任务参考图/音频，存本地，生成时再传 ComfyUI）============
@app.post("/api/upload")
def upload_ref(file: UploadFile = File(...), kind: str = Form("char")):
    """上传任务的参考图/音频，存到本地 uploads 目录，返回服务器端文件名。

    kind: char=角色图, env=环境图, audio=音频
    """
    watchdog.beat()
    try:
        ext = os.path.splitext(file.filename or "")[1].lower()
        prefix = {"char": "char", "env": "env", "audio": "audio"}.get(kind, "ref")
        if ext not in (".jpg", ".jpeg", ".png", ".bmp", ".webp", ".mp3", ".wav", ".flac", ".m4a"):
            raise HTTPException(400, "不支持该文件格式")
        safe_name = f"{prefix}_{uuid.uuid4().hex}{ext}"
        dest = os.path.join(config.UPLOAD_DIR, safe_name)
        if kind not in ("char", "env", "audio") or (kind == "audio") != (ext in {".mp3",".wav",".flac",".m4a"}):
            raise HTTPException(400, "上传类型与文件格式不符")
        _save_upload(file, dest, audio=kind=="audio")
        return {"filename": safe_name, "kind": kind}
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"上传失败: {e}")


@app.get("/api/upload/{filename}")
def get_upload(filename: str):
    """预览本地已上传的参考图。"""
    path = (Path(config.UPLOAD_DIR) / filename).resolve()
    if (path.parent != Path(config.UPLOAD_DIR).resolve() or not path.is_file()
            or path.suffix.lower() not in clib.IMAGE_EXTS | {".mp3", ".m4a", ".flac", ".wav"}):
        raise HTTPException(status_code=404, detail="文件不存在")
    return FileResponse(path)


# ============ LLM 优化接口（两段式第一步）============
def _error(exc):
    if isinstance(exc, PermissionError):
        return "本地文件被占用或没有写入权限，请检查工作台数据目录，再核对原任务"
    if isinstance(exc, (RuntimeError, ValueError, TimeoutError, FileNotFoundError)):
        return str(exc)[:320]
    return f"连接或处理失败（{type(exc).__name__}），请检查目标实例及对应服务"


@app.get("/api/updates")
async def updates(ids: str, after: str = ""):
    """Single long poll per tab. Read-only and independent of the watchdog heartbeat."""
    if not re.fullmatch(r"[0-9a-f]{32}(?:,[0-9a-f]{32}){0,2}", ids) or len(after) > 128:
        raise HTTPException(400, "任务列表无效")
    cursor = await _progress.wait(ids.split(","), after.split(","))
    if cursor is None:
        raise HTTPException(429, "进度连接过多，请稍后重试")
    return {"cursor": cursor}


@app.get("/api/capabilities")
def capabilities():
    return {"version": app.version, "live_updates": True, "writer": writer.status(), "hosted": hosted.capabilities(), "libtv": libtv.capabilities(),
            "video": "direct" if config.COMFYUI_BASE_URL else ("autodl" if ac.TOKEN else "unconfigured"),
            "max_seconds": config.TOTAL_DURATION_MAX,
            "min_story_seconds": config.STORY_SEGMENT_DURATION_MIN,
            "max_story_seconds": config.STORY_SEGMENT_DURATION_MAX,
            "story_limit": config.STORY_TOTAL_DURATION_MAX,
            "long_story_limit": min(story_timing.LONG_LIMIT,
                                    config.STORY_SEGMENT_MAX * config.STORY_SEGMENT_DURATION_MAX),
            "workflow": m3.profile_name(), "max_images": m3.image_limit(),
            "profile": profiles.selected(), "motion": profiles.selected() == "h3",
            "writer_setup": _installer.snapshot(),
            "frame": m3.frame_available(0), "max_hourly": ac.max_hourly() if ac.TOKEN and not config.COMFYUI_BASE_URL else None}


@app.post("/api/libtv/login")
def libtv_login():
    try:
        return libtv.login()
    except ValueError as exc:
        raise HTTPException(400,str(exc)) from None


@app.post("/api/libtv/projects")
def libtv_projects():
    try:
        return {"projects":libtv.projects(), **libtv.capabilities()}
    except ValueError as exc:
        raise HTTPException(400,str(exc)) from None


@app.post("/api/hosted/reload")
def reload_hosted():
    with _jobs_lock:
        if any(_is_hosted(job) and job["status"] not in {"done", "failed", "paused", "unknown"}
               for job in _jobs.values()):
            raise HTTPException(409, "托管任务进行中，请完成或暂停后再读取配置")
        try:
            return hosted.reload_settings()
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc


@app.get("/api/writer/setup")
def writer_setup_status():
    return _installer.snapshot()


class SetupRequest(BaseModel):
    action: Literal["install", "pause"]


@app.post("/api/writer/setup")
def writer_setup(req: SetupRequest):
    if req.action == "pause":
        return _installer.stop()
    with watchdog._lock, _draft_lock:
        if watchdog._active_jobs or _drafting:
            raise HTTPException(409, "工作台正在处理任务，请稍后再安装。")
        try:
            return _installer.start(_writer)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc


def _write_script(req, story=False, progress=None):
    if _installer.busy():
        raise HTTPException(409, "本机编剧正在安装，请等安装完成后再编剧。")
    text = (req.outline if story else req.theme).strip()
    if not text or (req.kinds and len(req.kinds) != req.ref_image_count):
        raise HTTPException(400, "请检查主题及参考图数量")
    try:
        if story:
            m1.shot_lengths(req.count, req.seconds, req.durations, long_story=req.long_story)
            m1.timeline_cues(req.cues, req.count)
        entries, _ = cast.prepare(req.ref_images)
        if not entries and req.ref_image_count:
            entries = cast.for_count(req.ref_image_count, req.kinds)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    needs_cloud = writer.provider() == "autodl"
    if needs_cloud:
        watchdog.job_started()
    try:
        with _writer:
            uid = None
            if needs_cloud:
                if config.COMFYUI_BASE_URL:
                    raise RuntimeError("独立 ComfyUI 请搭配本机编剧或外部编剧接口")
                uid = _select(allow_start=False)["uuid"]
            kwargs = dict(entries=entries, instance_uuid=uid, ratio=req.aspect_ratio, progress=progress)
            common = {"cast_id": cast.fingerprint(entries) if req.ref_images else "",
                      "writer": writer.status(), "cast": entries}
            if story:
                data = m1.generate_story_segments(text, count=req.count, seconds=req.seconds, cues=req.cues,
                                                  durations=req.durations, long_story=req.long_story, **kwargs)
                return {**data, **common}
            script = m1.generate_script(text, duration=req.duration_sec, **kwargs)
            result = {**m1.parse_script_to_segments(script), **common}
            try:
                result["saved_path"] = m1.save_script(script)
            except OSError:
                # The additional text copy must never invalidate a complete model response.
                result.update(saved_path="", save_warning="未能另存提示词 TXT 文件。可直接复制下方原文。")
            return result
    except Exception as e:
        reason = _error(e)
        code = 422 if isinstance(e, ValueError) else 502
        if isinstance(e, (TimeoutError, requests.Timeout)) or "超时" in reason:
            code = 504
        if isinstance(e, requests.Timeout):
            reason = "编剧服务响应超时。请检查编剧端点和可用资源"
        raise HTTPException(code, f"编剧失败，{reason}。单段可用原文直接生成。") from e
    finally:
        if needs_cloud:
            watchdog.job_finished()


@app.post("/api/optimize")
def optimize(req: OptimizeRequest):
    return _write_script(req)


@app.post("/api/story/optimize")
def story_optimize(req: StoryOptimizeRequest):
    return _write_script(req, story=True)


@app.post("/api/story/review")
def review_storyboard(req: storyboard.Board):
    """Validate a portable storyboard entirely on this computer."""
    try:
        return storyboard.review(req)
    except (OSError, ValueError) as exc:
        raise HTTPException(400, _error(exc)) from exc


class DraftRequest(ReferenceHints):
    mode: Literal["single", "story"]
    theme: str = ""
    outline: str = ""
    duration_sec: int | None = Field(default=None, ge=1, le=config.TOTAL_DURATION_MAX)
    count: int = Field(4, ge=2, le=6)
    seconds: int = Field(5, ge=4, le=48)
    cues: list[str] = Field(default_factory=list, max_length=6)
    durations: list[StrictInt] = Field(default_factory=list, max_length=6)
    long_story: StrictBool = False


_draft_lock = threading.Lock()
_drafting = set()
_draft_progress = {}
_unsaved_drafts = {}
_DRAFT_LIMIT = 3


def _draft_file(draft_id):
    if not re.fullmatch(r"[a-f0-9]{32}", draft_id):
        raise HTTPException(400, "编剧请求编号无效")
    return Path(config.PROMPTS_DIR) / f"draft_{draft_id}.json"


def _put_draft(path, record):
    save_json(path, record)


def _get_draft(path):
    # All callers hold _draft_lock. Retry only the local write, never the writer.
    if path in _unsaved_drafts:
        record = _unsaved_drafts[path]
        try:
            _put_draft(path, record)
        except OSError:
            return dict(record, storage_error=True)
        del _unsaved_drafts[path]
        return record
    if not path.is_file():
        raise HTTPException(404, "本机未找到该编剧任务")
    record = json.loads(path.read_text(encoding="utf8"))
    if record["status"] == "writing" and path not in _drafting:
        record.update(status="failed", message="本地服务曾中断，未重新请求编剧。可自行重试。")
    elif record["status"] == "writing" and path in _draft_progress:
        record["progress"] = _draft_progress[path]
    return record


def _draft_worker(path, record, req):
    def report(chars, complete):
        # The stream is transient. Only the complete, validated draft goes on disk.
        with _draft_lock:
            _draft_progress[path] = {"chars": chars, "completed": complete,
                                     "total": req.count if req.mode == "story" else 1}
        _progress.signal(record["draft_id"], partial=True)

    try:
        result = _write_script(req, req.mode == "story", report)
        record.update(status="done", result=result)
    except HTTPException as exc:
        record.update(status="failed", message=exc.detail)
    except Exception as exc:
        record.update(status="failed", message=_error(exc))
    finally:
        with _draft_lock:
            try:
                _put_draft(path, record)
            except OSError:
                _unsaved_drafts[path] = record
            finally:
                _drafting.discard(path)
                _draft_progress.pop(path, None)
        _progress.signal(record["draft_id"])


@app.post("/api/drafts/{draft_id}")
def start_draft(draft_id: str, req: DraftRequest):
    """Persist a writing attempt independently of the browser's HTTP connection."""
    path = _draft_file(draft_id)
    try:
        if req.mode == "story":
            m1.shot_lengths(req.count, req.seconds, req.durations, long_story=req.long_story)
            m1.timeline_cues(req.cues, req.count)
        elif req.durations or req.cues or req.long_story:
            raise ValueError("单片请使用单片时长和画面描述")
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    # Empty fields introduced in later versions must not invalidate old IDs.
    omitted = {k for k in ("cues", "durations", "long_story") if not getattr(req, k)}
    digest = hashlib.sha256(req.model_dump_json(exclude=omitted).encode()).hexdigest()
    with _draft_lock:
        if path in _unsaved_drafts or path.exists():
            record = _get_draft(path)
            if record["digest"] != digest:
                raise HTTPException(409, "编剧编号已用于另一份草稿")
            return record
        if _installer.busy():
            raise HTTPException(409, "本机编剧正在安装，请等安装完成后再编剧。")
        if len(_drafting) >= _DRAFT_LIMIT:
            raise HTTPException(429, "三份草稿都在编剧，请稍后再试")
        if len(_drafting) + len(_unsaved_drafts) >= _DRAFT_LIMIT:
            # Never evict a finished draft to make room for another paid request.
            for pending in list(_unsaved_drafts):
                if not _get_draft(pending).get("storage_error"):
                    break
            else:
                raise HTTPException(507, "旧草稿仍无法保存，请检查 prompts 目录权限与磁盘空间。未请求编剧。")
        record = dict(draft_id=draft_id, digest=digest, status="writing", started_at=time.time())
        try:
            _put_draft(path, record)
        except OSError as exc:
            raise HTTPException(507, "无法创建草稿，请检查 prompts 目录权限与磁盘空间。未请求编剧。") from exc
        _drafting.add(path)
        try:
            threading.Thread(target=_draft_worker, args=(path, record.copy(), req), daemon=True).start()
        except Exception:
            _drafting.discard(path)
            raise
        return record


@app.get("/api/drafts/{draft_id}")
def get_draft(draft_id: str):
    with _draft_lock:
        return _get_draft(_draft_file(draft_id))


def _links(req, selected=None):
    """Each link describes how a clip starts. A deliberate cut never references the preceding clip."""
    if not isinstance(req, StoryGenerateRequest):
        return []
    mode = selected or req.transition
    if req.video_backend != "classic":
        slots = 7 if req.quality in hosted.LARGE else 9
        can_frame = req.video_backend in hosted.LOCAL_UPLOADS and sum(bool(r.get("image")) for r in req.ref_images) < slots
        if mode == "motion":
            raise ValueError("托管 API 不支持实例的运动与声音缓存")
        if mode == "frame" and not can_frame and req.continuity:
            raise ValueError("强制尾帧需要自动传图，并预留一个图槽")
        mode = "frame" if mode != "cut" and can_frame else "cut"
    # A new revision does not assume that the old instance or its latent files still exist.
    links = []
    for i, seg in enumerate([{}] * req.count if req.auto_plan else req.segments):
        if not i or not req.continuity or seg.get("cut") is True or i < req.reuse_count:
            links.append("cut")
        elif i == req.reuse_count and mode != "cut" and req.video_backend == "classic":
            links.append("frame" if m3.frame_available(sum(bool(r.get("image")) for r in req.ref_images))
                         else "cut")
        else:
            links.append(mode)
    return links


def _check_inputs(req):
    if req.video_backend == "classic" and req.quality in ("hd", "detail"):
        raise ValueError("所选画质仅用于平台托管，请重新选择实例画质")
    if req.ref_audios:
        raise ValueError("参考音频暂未接入，请移除后提交")
    entries, paths = cast.prepare(req.ref_images)
    if req.cast_id and cast.fingerprint(entries) != req.cast_id:
        raise ValueError("角色描述或参考图已更新，请用当前资料重新编剧后生成")
    if req.video_backend != "classic":
        _links(req)
        return entries, paths
    limit = m3.image_limit()
    if len(paths) > limit:
        raise ValueError(f"当前工作流最多 {limit} 张参考图")
    links = _links(req)
    if "motion" in links and profiles.selected() != "h3":
        raise ValueError("自定义模板请使用尾帧衔接或独立镜头")
    if "frame" in links and not m3.frame_available(len(paths)):
        raise ValueError("连续故事需要留出一个画面衔接图槽，请减少参考图或关闭尾帧衔接")
    return entries, paths


def _prepare_media(media, paths, entries):
    hashes = [entry["sha256"] for entry in entries if entry["picture"]]
    keys = []
    for path, digest in zip(paths, hashes, strict=True):
        key = media.stage(path, digest)
        keys.append(key)
        if isinstance(key, hosted.InlineImage):
            hosted.check_inline_size(keys)
    return keys


@app.post("/api/hosted/check-images")
def check_direct_images(req: VideoRequest):
    """Inspect local files only. No cloud requests, credentials, job or encoded data returned."""
    if req.video_backend != "hosted_direct" or req.hosted_urls:
        raise HTTPException(400, "本机检查仅接受直传参考图")
    try:
        entries, paths = _check_inputs(req)
        if not paths:
            raise ValueError("请先选择本机参考图")
        if len(paths) > (7 if req.quality in hosted.LARGE else 9):
            raise ValueError("所选画质的参考图数量超限，请减少图片")
        images = _prepare_media(DirectMedia(), paths, entries)
        return {"count": len(images), "inline_bytes": hosted.check_inline_size(images),
                "limit_bytes": hosted.MAX_INLINE_BYTES}
    except (ValueError, OSError) as exc:
        raise HTTPException(400, _error(exc) if isinstance(exc, ValueError) else "本机参考图无法读取") from None


@app.post("/api/prompt/strengthen")
def strengthen_prompt(req: GenerateRequest):
    """Explicit local redraft. No writer, uploader or generation queue."""
    try:
        entries, _ = _check_inputs(req)
        lines = cast.appearance_lines(entries)
        if not lines:
            raise ValueError("请先选择带图的仓库角色")
        script = cast.bind(req.script or req.theme, entries, req.theme)
        return {"script": m1.with_visuals(script, lines), "cast_id": cast.fingerprint(entries)}
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/prompt/preview")
def preview(req: GenerateRequest):
    """Exact raw prompt after character binding, with no LLM or cloud side effects."""
    try:
        entries, _ = _check_inputs(req)
        return {"script": cast.bind(req.script or req.theme, entries, req.theme),
                "cast": entries, "cast_id": cast.fingerprint(entries)}
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


def _checkpoint(job_id):
    return Path(config.LOGS_DIR) / f"job_{job_id}.json"


def _has_new_clips(job):
    """A retake can have previous clips even before selecting a remote service."""
    return len(job.get("segment_paths", [])) > job.get("request", {}).get("reuse_count", 0)


class CheckpointError(RuntimeError):
    """No new external action may start after a failed local checkpoint."""


@app.exception_handler(CheckpointError)
async def checkpoint_failure(request, exc):
    return JSONResponse({"detail": str(exc), "code": "checkpoint_failed"}, status_code=507)


def _save(job_id, *, observed=False, **changes):
    """Persist intent before acting. A cloud receipt, once observed, must survive in memory."""
    with _jobs_lock:
        job = _jobs.get(job_id, {})
        if "status" in changes and changes["status"] != job.get("status"):
            changes["stage_started_at"] = time.time()
        record = {**job, **changes}
        record.pop("storage_error", None)
        try:
            save_json(_checkpoint(job_id), record)
        except OSError as exc:
            if observed:
                job.update(changes, storage_error=True)
                _progress.signal(job_id)
            raise CheckpointError("本机无法保存任务进度，请检查 logs 目录权限与磁盘空间，再核对原任务") from exc
        job.pop("storage_error", None)
        job.update(changes)
        _jobs[job_id] = job
        _progress.signal(job_id)


def _record_outcome(job_id, **changes):
    """End states remain visible and protected even when the disk is unavailable."""
    try:
        _save(job_id, observed=True, **changes)
    except CheckpointError:
        pass  # The status endpoint exposes storage_error until the next successful write.


def _restore_jobs():
    for path in Path(config.LOGS_DIR).glob("job_*.json"):
        job_id = path.stem[4:]
        if path.is_symlink() or not re.fullmatch(r"[0-9a-f]{32}", job_id):
            continue
        try:
            job = json.loads(path.read_text(encoding="utf8"))
            if job["status"] not in ("failed", "done", "paused", "unknown"):
                if job.get("libtv_nodes"):
                    job.update(status="paused", message="服务已重启，请核对 LibTV 画布。只能取回，不会重复创建节点。")
                elif job.get("prompt_id") or (_has_new_clips(job) and not job.get("submitting")):
                    job.update(status="paused", message="服务已重启，可继续取回原任务")
                elif job.get("submitting"):
                    history = "AutoDL 托管调用日志" if _is_hosted(job) else "原实例队列和历史"
                    job.update(status="unknown", message="提交结果未确认，请核对" + history)
                else:
                    job.update(status="failed", message="本地服务曾中断，请核对已完成分段及计费状态")
            _jobs[job_id] = job
        except (OSError, ValueError, KeyError, TypeError):
            print(f"[恢复] 记录无法读取，请核对 {path.name}")


def _is_hosted(job):
    return job.get("request", {}).get("video_backend", "classic") != "classic"


def _launch(job_id, urls=()):
    managed = not _is_hosted(_jobs[job_id])
    if managed:
        watchdog.job_started()
    try:
        threading.Thread(target=_worker, args=(job_id, urls), daemon=True).start()
    except Exception:
        if managed:
            watchdog.job_finished()
        job = _jobs[job_id]
        status = "unknown" if job.get("submitting") else (
            "paused" if job.get("prompt_id") or job.get("libtv_nodes") or _has_new_clips(job) else "failed")
        _record_outcome(job_id, status=status, message="后台线程启动失败")
        raise


def _reusable(req, entries):
    """Reuse only verified, completed local clips. The prior job and all media stay untouched."""
    if not req.source_job_id and not req.reuse_count:
        return [], []
    previous = _jobs.get(req.source_job_id)
    n = req.reuse_count
    if not previous or previous["mode"] != "story" or not 0 < n < len(req.segments):
        raise ValueError("请从原故事里选择要重拍的段落")
    if previous["status"] not in ("done", "failed") and not previous.get("released"):
        raise ValueError("原任务尚未结束，请先核对或取回原任务")
    old = previous["request"]
    source = previous.get("story", {}).get("segments") or old["segments"]
    if (old["aspect_ratio"] != req.aspect_ratio or entries != previous["cast"]
            or len(previous["segment_paths"]) < n or len(previous["clips"]) < n):
        raise ValueError("复用需要原任务的画幅、角色、参考图和已下载的片段")
    for i in range(n):
        if any(req.segments[i].get(k) != source[i].get(k) for k in ("duration_sec", "prompt")):
            raise ValueError(f"第 {i+1} 段已修改，请从该段或更早位置重拍")
    paths = previous["segment_paths"][:n]
    for path in paths:
        file = Path(path)
        if file.resolve().parent != Path(config.OUTPUTS_DIR).resolve() or not file.is_file():
            raise ValueError("原片段已移走，请恢复后再试")
    return list(paths), previous["clips"][:n]


def _enqueue(req, story):
    job_id = req.request_id or uuid.uuid4().hex
    body = req.model_dump()
    with watchdog._lock, _jobs_lock:
        if job_id in _jobs:
            job = _jobs[job_id]
            if job["mode"] != ("story" if story else "single") or type(req)(**job["request"]).model_dump() != body:
                raise HTTPException(409, "请求编号已用于其他内容")
            return {"job_id": job_id, "status": job["status"], "total": job["total"]}
        try:
            if req.video_backend == "hosted_temp" and not req.allow_public_upload:
                raise ValueError("需要确认本次向 tmpfiles.org 临时公开传图，未提交任务")
            entries, paths = _check_inputs(req)
            module4._ffmpeg_path()
            previous_paths, previous_clips = [], []
            if story:
                m1.timeline_cues(req.cues, req.count if req.auto_plan else len(req.segments))
            if story and req.auto_plan:
                if req.reuse_count or req.source_job_id or req.segments or not req.outline.strip():
                    raise ValueError("自动成片只需要故事主题和分段参数，请勿同时提交已有分镜")
                m1.shot_lengths(req.count, req.seconds, req.durations, long_story=req.long_story)
            elif story:
                m1.validate_segments(req.segments, long_story=req.long_story)
                if req.durations and req.durations != [seg["duration_sec"] for seg in req.segments]:
                    raise ValueError("逐段时长与分镜不一致，未提交")
                previous_paths, previous_clips = _reusable(req, entries)
            quote = None
            urls = tuple(v.get_secret_value() for v in req.hosted_urls)
            if req.video_backend == "classic":
                if urls:
                    raise ValueError("实例模式不接收托管链接")
                template = m3.load_workflow_template()
                m3.validate_template(template, len(paths), "frame" in _links(req))
                profile_hash = profiles.signature(template, m3._bindings())
            if story:
                for seg in req.segments:
                    cast.bind(seg["prompt"], entries, req.outline)
                themes = ([f"第 {i+1} 段" for i in range(req.count)] if req.auto_plan else
                          [str(s.get("summary", "")) for s in req.segments])
            else:
                themes = [req.theme] if req.theme.strip() else [t for t in req.themes if t.strip()]
                if not themes:
                    raise ValueError("主题不能为空")
                if req.script.strip():
                    m1.check_duration_header(req.script, req.duration_sec)
                    cast.bind(req.script, entries, req.theme)
            if req.video_backend != "classic":
                if story:
                    durations = (m1.shot_lengths(req.count, req.seconds, req.durations, long_story=req.long_story)
                                 if req.auto_plan else [x["duration_sec"] for x in req.segments[req.reuse_count:]])
                else:
                    durations = [req.duration_sec] * len(themes)
                if req.video_backend == "libtv":
                    if not req.confirm_libtv:
                        raise ValueError("请确认发送到指定 LibTV 画布。")
                    libtv.validate(req, durations)
                    profile_hash = req.libtv_model
                else:
                    quote = hosted.quote(req, durations, len(paths))
                    hosted.validate_links(urls, len(paths) if req.video_backend == "hosted" else 0)
                    profile_hash = quote["workflow"]
            elif not config.COMFYUI_BASE_URL and not ac.TOKEN:
                raise ValueError("请先设置 TSSL_COMFYUI_URL 或 AutoDL 凭据，再提交视频")
            will_write = req.auto_plan if story else not req.script.strip()
            if will_write and _installer.busy():
                raise ValueError("本机编剧正在安装，未启动算力。请等安装完成后再试。")
            if will_write and (not writer.status()["configured"] or
                               ((config.COMFYUI_BASE_URL or req.video_backend != "classic") and writer.provider() == "autodl")):
                raise ValueError("请配置本机编剧或独立编剧接口，单段可用原文直接生成")
        except (ValueError, FileNotFoundError) as e:
            raise HTTPException(400, str(e)) from e
        subs = [dict(index=i, theme=t, status="queued", output_path=None)
                for i, t in enumerate(themes)]
        for i, path in enumerate(previous_paths):
            subs[i].update(status="done", message="沿用原片", output_path=path)
        title = " ".join(req.story_title.split())[:80] if story and not req.auto_plan else ""
        _save(job_id, status="queued", request=body, mode="story" if story else "single", display_title=title,
              total=len(themes), themes=themes, started_at=time.time(), message="已排队",
              cast=entries, plans=[], seed=secrets.randbits(48), clips=previous_clips,
              workflow="libtv" if req.video_backend=="libtv" else ("hosted" if quote else profiles.selected()),
              workflow_id=profile_hash, hosted_quote=quote,
              subs=subs, segment_paths=previous_paths, prompt_ids=[],
              prompt_id=None, output_path=None)
        _launch(job_id, urls)
    return {"job_id": job_id, "status": "queued", "total": len(themes)}


@app.post("/api/story/generate")
def story_generate(req: StoryGenerateRequest):
    if req.video_backend != "classic":
        raise HTTPException(400, "请使用托管故事接口")
    return _enqueue(req, True)


@app.post("/api/generate")
def generate(req: GenerateRequest):
    if req.video_backend != "classic":
        raise HTTPException(400, "请使用托管生成接口")
    return _enqueue(req, False)


@app.post("/api/hosted/generate")
def hosted_generate(req: GenerateRequest):
    if req.video_backend == "classic" or req.themes:
        raise HTTPException(400, "请指定托管模式和单条主题")
    return _enqueue(req, False)


@app.post("/api/hosted/story/generate")
def hosted_story_generate(req: StoryGenerateRequest):
    if req.video_backend == "classic":
        raise HTTPException(400, "请指定托管模式")
    if "transition" not in req.model_fields_set:
        req.transition = "auto"
    return _enqueue(req, True)


class Recovery(BaseModel):
    allow_public_upload: bool = Field(default=False, strict=True)
    task_id: str = Field(default="", pattern=r"^[a-zA-Z0-9_-]{8,128}$|^$")
    hosted_urls: list[SecretStr] = Field(default_factory=list, max_length=9)
    retrieve_only: bool = False


@app.post("/api/generate/{job_id}/resume")
def resume(job_id: str, recovery: Recovery | None = None):
    recovery = recovery or Recovery()
    urls = tuple(v.get_secret_value() for v in recovery.hosted_urls)
    with watchdog._lock, _jobs_lock:
        job = _jobs.get(job_id)
        if job and _is_hosted(job):
            if job["request"]["video_backend"]=="libtv":
                if (job["status"] not in ("paused","unknown") or not job.get("libtv_nodes")
                        or not recovery.retrieve_only or urls or recovery.task_id or recovery.allow_public_upload):
                    raise HTTPException(409,"LibTV 仅支持从原画布取回已完成的节点。")
                _save(job_id,status="queued",message="正在取回 LibTV 成片",retrieve_only=True)
                _launch(job_id)
                return {"job_id":job_id}
            if job["status"] not in ("paused", "unknown"):
                raise HTTPException(409, "托管任务正在处理或已结束")
            if (job["status"] == "unknown") != bool(recovery.task_id):
                raise HTTPException(409, "请仅在回执不明时提供原托管任务编号")
            if recovery.retrieve_only and (urls or not (job.get("prompt_id") or recovery.task_id)):
                raise HTTPException(409, "仅取回需要原任务编号，无需提供图片链接")
            pending = bool(job.get("prompt_id") or recovery.task_id)
            if (job["request"]["video_backend"] == "hosted_temp" and not recovery.retrieve_only
                    and len(job["segment_paths"]) + int(pending) < job["total"]
                    and not recovery.allow_public_upload):
                raise HTTPException(409, "请确认续拍时向 tmpfiles.org 临时公开传图，或只取回已提交段")
            if recovery.task_id and any(recovery.task_id in x.get("prompt_ids", [])
                                        for x in _jobs.values() if _is_hosted(x)):
                raise HTTPException(409, "此编号已经绑定过，请核对调用日志")
            if not recovery.task_id:
                _save(job_id, status="queued", retrieve_only=recovery.retrieve_only, message="正在恢复托管任务")
                _launch(job_id, urls)
                return {"job_id": job_id}
        elif urls or recovery.task_id or recovery.retrieve_only:
            raise HTTPException(409, "实例任务不接收托管编号或链接")
        elif not job or (job["status"] != "paused" and not
                         (job["status"] == "unknown" and job.get("client_id"))):
            raise HTTPException(409, "任务不可恢复或已在处理中")
        else:
            _save(job_id, status="queued", released=False, message="正在恢复原任务")
            _launch(job_id)
            return {"job_id": job_id}
    # Validate before binding; never query the network under the watchdog lock.
    try:
        hosted.query(recovery.task_id)
    except (RuntimeError, ValueError) as exc:
        raise HTTPException(409, "托管编号核对失败，请确认账号和任务编号") from exc
    with _jobs_lock:
        if job["status"] != "unknown" or any(recovery.task_id in x.get("prompt_ids", [])
                                              for x in _jobs.values() if _is_hosted(x)):
            raise HTTPException(409, "任务已变化，请刷新")
        _save(job_id, status="queued", submitting=False, prompt_id=recovery.task_id, retrieve_only=recovery.retrieve_only,
              prompt_ids=job["prompt_ids"]+[recovery.task_id], message="正在取回已核对的托管任务")
        _launch(job_id, urls)
    return {"job_id": job_id}


def _can_restart(job):
    """No cloud prompt has ever been attempted. Submitted jobs use the read-only recovery path."""
    return (not _is_hosted(job) and job.get("status") == "failed" and job.get("failure_stage") in (None, "booting")
            and bool(job.get("plans")) and not job.get("instance_uuid")
            and job.get("startup_confirmed") is not False
            and not _has_new_clips(job)
            and not any(job.get(field) for field in ("submitting", "client_id", "prompt_id",
                                                     "prompt_ids", "uploaded")))


@app.post("/api/generate/{job_id}/retry-start")
def retry_start(job_id: str):
    """Explicit paid retry of a confirmed pre-submit failure, reusing the immutable script."""
    with watchdog._lock, _jobs_lock:
        job = _jobs.get(job_id)
        if not job or not _can_restart(job) or _pending:
            raise HTTPException(409, "不能确认开机或提交状态，未重试，请核对原任务")
        if job.get("workflow_id") != profiles.signature(m3.load_workflow_template(), m3._bindings()):
            raise HTTPException(409, "请先恢复原工作流及映射")
        req = (StoryGenerateRequest if job["mode"] == "story" else GenerateRequest)(**job["request"])
        try:
            entries, _ = _check_inputs(req)
            if entries != job["cast"]:
                raise ValueError("角色或参考图已更改，请重新编剧")
            if job["mode"] == "story" and req.reuse_count:
                _reusable(req, entries)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        _save(job_id, status="queued", failure_stage=None, power_message=None, message="正在使用原分镜重新连接")
        _launch(job_id)
    return {"job_id": job_id}


@app.post("/api/generate/{job_id}/release")
def release(job_id: str):
    """确认已在远端核对后，解除这一任务的关机保护。保留历史记录。"""
    with watchdog._lock, _jobs_lock:
        job = _jobs.get(job_id)
        if not job or _is_hosted(job) or job["status"] not in ("paused", "unknown"):
            raise HTTPException(409, "仅可解除已暂停或未确认的任务")
        _save(job_id, released=True)
        watchdog.beat()
    return {"job_id": job_id, "released": True}


def _worker(job_id, urls=()):
    job = _jobs[job_id]
    try:
        if job.get("request", {}).get("video_backend")=="libtv":
            _libtv_pipeline(job_id,job)
        elif _is_hosted(job):
            _hosted_pipeline(job_id, job, urls)
        else:
            _pipeline(job_id, job)
    except Exception as e:
        if job.get("libtv_nodes"):
            status = "paused"
        elif isinstance(e, m3.SubmissionUnknown) or (job.get("submitting") and not isinstance(e, m3.GenerationFailed)):
            status = "unknown"
        elif not isinstance(e, m3.GenerationFailed) and (
                job.get("prompt_id") or _has_new_clips(job)):
            status = "paused"
        else:
            status = "failed"
        _record_outcome(job_id, status=status, message=_error(e), failure_stage=job["status"],
                        released=(len(job["segment_paths"]) == job["total"]))
    finally:
        if not _is_hosted(job):
            watchdog.job_finished()
            if job["status"] in ("done", "failed") and job["request"].get("shutdown_after"):
                _shutdown_after(job_id, job)


def _shutdown_after(job_id, job):
    uid = job.get("instance_uuid") or job.get("startup_target")
    with watchdog._lock:
        if not uid or not _owned or uid != _active_instance_uuid:
            _record_outcome(job_id, power_message="未取得本工作台开机归属，保持原状态")
            return
        try:
            result = watchdog.shutdown(expected=uid)
        except ShutdownUnconfirmed:
            result = {"status": "unconfirmed"}
        except Exception as e:
            _record_outcome(job_id, power_message="保留实例，请检查队列与费用。" + _error(e))
            return
    deadline = time.monotonic() + 60
    for attempt in range(15):
        if attempt:
            if time.monotonic() >= deadline:
                break
            time.sleep(min(4, max(0, deadline-time.monotonic())))
        try:
            stopped = result["status"] == "stopped" or ac.AutoDLClient().get_status(uid) in ac.INACTIVE
        except (requests.RequestException, RuntimeError, ValueError):
            continue
        if stopped:
            _record_outcome(job_id, power_message="已确认关机")
            return
    msg = ("关机回执中断，未重复发送。请立即在 AutoDL 核对状态与费用。"
           if result["status"] == "unconfirmed" else "关机已申请，请核实最终状态")
    _record_outcome(job_id, power_message=msg)


def _make_plans(job_id, job, req, entries, uid=None):
    plans = []
    def report(chars, complete):
        # Progress is not a checkpoint and must not cause a disk write on each token.
        with _jobs_lock:
            label = (f"已写完 {complete}/{req.count} 段" if job["mode"] == "story"
                     else f"正在编写第 {len(plans)+1} 条")
            job["message"] = f"本机编剧 · {label} · 已收到 {chars} 字符"
        _progress.signal(job_id, partial=True)

    if job["mode"] == "story" and req.auto_plan:
        _save(job_id, status="writing", message=f"编剧正在把主题拆为 {req.count} 段")
        with _writer:
            film = m1.generate_story_segments(req.outline, entries=entries, count=req.count, cues=req.cues,
                                              seconds=req.seconds, durations=req.durations, long_story=req.long_story,
                                              ratio=req.aspect_ratio, instance_uuid=uid,
                                              progress=report)
        themes = [seg["summary"] for seg in film["segments"]]
        _save(job_id, story=film, themes=themes,
              subs=[dict(job["subs"][i], theme=t) for i, t in enumerate(themes)])
    for i, theme in enumerate(job["themes"]):
        if job["mode"] == "story":
            seg = (job["story"]["segments"] if req.auto_plan else req.segments)[i]
            script, duration = seg["prompt"], seg["duration_sec"]
        else:
            script = req.script
            if not script.strip():
                _save(job_id, status="writing", message=f"正在编写第 {i+1} 条剧本")
                with _writer:
                    script = m1.generate_script(theme, instance_uuid=uid, entries=entries,
                                                duration=req.duration_sec, ratio=req.aspect_ratio, progress=report)
            duration = req.duration_sec or m1.parse_script_to_segments(script)["duration_sec"]
        plans.append({"script": cast.bind(script, entries, getattr(req, "outline", theme)),
                      "duration_sec": duration})
    _save(job_id, plans=plans)


def _resume_url(uid, job):
    if uid == "direct":
        if not config.COMFYUI_BASE_URL or _url_hash(config.COMFYUI_BASE_URL) != job.get("direct_id"):
            raise RuntimeError("原 ComfyUI 地址已变化，未提交任务，请切回原配置")
        return config.COMFYUI_BASE_URL
    cloud = ac.AutoDLClient()
    if cloud.get_status(uid) != "running":
        raise RuntimeError("原实例未运行，未自动开机，请核对控制台")
    return cloud.probe(uid)


def _url_hash(url):
    return hashlib.sha256(url.rstrip("/").encode()).hexdigest()


def _libtv_pipeline(job_id, job):
    """Create canvas drafts once. Every resume is a download-only operation."""
    story = job["mode"]=="story"
    req = (StoryGenerateRequest if story else GenerateRequest)(**job["request"])
    project = req.libtv_project
    paths = list(job["segment_paths"])
    start = getattr(req,"reuse_count",0)
    if job.get("retrieve_only"):
        for i in range(len(paths),job["total"]):
            name = job["libtv_nodes"][i-start]
            dest = str(Path(config.OUTPUTS_DIR)/f"{job_id}_seg{i+1:02d}.mp4")
            _save(job_id,status="downloading",message=f"正在取回 LibTV 节点 {name}",
                  current_prompt=libtv.prompt(job["plans"][i]["script"]))
            verified = libtv.download(project,name,dest)
            _store_clip(job_id,job,i,name,dest,paths,verified=verified)
        _finish_video(job_id,job,req,paths)
        return
    if job.get("libtv_nodes"):
        raise ValueError("请在 LibTV 核对原节点，不会重复创建。")
    if (req.auto_plan if story else not req.script.strip()) and writer.provider()=="autodl":
        raise ValueError("LibTV 请使用本机或独立编剧。")
    _make_plans(job_id,job,req,job["cast"])
    entries, local = _check_inputs(req)
    if entries != job["cast"]:
        raise ValueError("角色或参考图已变更，未上传。")
    plans = job["plans"][start:]
    if any(len(libtv.prompt(p["script"]).encode("utf-16-le")) > 56000 for p in plans):
        raise ValueError("单段提示词超出命令行长度限制，请缩短后再试。")
    _save(job_id,status="uploading",message="正在核对 LibTV 项目和模型规格")
    libtv.preflight(project,req.quality,req.aspect_ratio,[p["duration_sec"] for p in plans],len(local),req.libtv_model)
    prefix = "TSSL-"+job_id[:12]
    refs = [f"{prefix}-img{n+1}" for n in range(len(local))]
    nodes = [f"{prefix}-shot{n+1:02d}" for n in range(start,job["total"])]
    _save(job_id,libtv_nodes=nodes,links=_links(req),libtv_prepared=0)
    hashes = [e["sha256"] for e in entries if e["picture"]]
    for n,(path,digest) in enumerate(zip(local,hashes,strict=True)):
        _save(job_id,message=f"正在发送参考图 {n+1}/{len(local)} 到 LibTV")
        libtv.upload(project,refs[n],clean_png(path,digest),n)
    for n,plan in enumerate(plans):
        _save(job_id,message=f"正在创建 LibTV 草稿 {n+1}/{len(plans)}",current_prompt=libtv.prompt(plan["script"]))
        libtv.create(project,nodes[n],refs,plan["script"],plan["duration_sec"],req.aspect_ratio,req.quality,n,req.libtv_model)
        _save(job_id,libtv_prepared=n+1)
    _save(job_id,status="paused",message="草稿已送达。请在 LibTV 核对画面、连线和费用，生成完成后回这里取回。")


def _hosted_pipeline(job_id, job, urls):
    """One durable receipt per segment. All instance and native ComfyUI calls stay separate."""
    story = job["mode"] == "story"
    req = (StoryGenerateRequest if story else GenerateRequest)(**job["request"])
    paths, entries, total = list(job["segment_paths"]), job["cast"], job["total"]
    plan = job["hosted_quote"]
    if not job.get("plans"):
        if (req.auto_plan if story else not req.script.strip()) and writer.provider() == "autodl":
            raise ValueError("托管生成请使用本机或独立编剧")
        _make_plans(job_id, job, req, entries)
    if story and not job.get("links"):
        _save(job_id, links=_links(req))
    media = None
    keys = []
    checked = False
    for i in range(len(paths), total):
        pid = job.get("prompt_id")
        path = str(Path(config.OUTPUTS_DIR) / f"{job_id}_seg{i+1:02d}.mp4")
        if not pid:
            if job.get("retrieve_only"):
                _save(job_id, status="paused", message=f"已取回原片。尚有 {total-i} 段未提交，确认续拍后才会继续计费。")
                return
            if job.get("submitting"):
                raise m3.SubmissionUnknown("请先核对托管调用日志，不会重发")
            if not checked:
                current, local = _check_inputs(req)
                if current != entries:
                    raise ValueError("角色或参考图已变更，未提交新分段")
                lengths = [p["duration_sec"] for p in job["plans"][getattr(req, "reuse_count", 0):]]
                if hosted.quote(req, lengths, len(local)) != plan:
                    raise ValueError("工作流、时长或估价发生变化，未提交新分段")
                for k in range(i, total):
                    hosted.check_prompt(_hosted_script(job, k, len(local)), plan["workflow"])
                if req.video_backend in hosted.LOCAL_UPLOADS:
                    factory, label = {
                        "hosted_direct": (DirectMedia, "正在本机处理参考图，稍后随任务直传 AutoDL"),
                        "hosted_temp": (TemporaryMedia, "正在向 tmpfiles.org 临时传图"),
                        "hosted_s3": (hosted.PrivateMedia, "正在向自有私有存储暂存参考图"),
                    }[req.video_backend]
                    _save(job_id, status="uploading", message=label)
                    media = factory()
                    keys = _prepare_media(media, local, entries)
                else:
                    hosted.validate_links(urls, len(local))
                checked = True
            images = [media.link(k) for k in keys] if media else list(urls)
            script = _hosted_script(job, i, len(images))
            if story and job["links"][i] == "frame":
                _save(job_id, status="uploading", message=f"正在准备第 {i} 段尾帧参考")
                images.append(media.link(media.stage(module4.end_frame(paths[-1]))))
            body = hosted.payload(plan, script, job["plans"][i]["duration_sec"], images, job["seed"]+i)
            _save(job_id, status="generating", submitting=True, current_prompt=script, submit_started_at=time.time(),
                  message=f"正在提交托管任务 · 第 {i+1}/{total} 段")
            pid = hosted.submit(plan["workflow"], body)
            _save(job_id, observed=True, prompt_id=pid, prompt_ids=job["prompt_ids"]+[pid], submitting=False)
        def progress(label):
            with _jobs_lock:
                message = f"托管{label} · 第 {i+1}/{total} 段"
                if job.get("message") != message:
                    job["message"] = message
                    _progress.signal(job_id)
        _save(job_id, status="generating", message=f"正在查询托管任务 · 第 {i+1}/{total} 段")
        hosted.retrieve(pid, path, progress)
        _store_clip(job_id, job, i, pid, path, paths)
    _finish_video(job_id, job, req, paths)


def _hosted_script(job, i, image_count):
    script = job["plans"][i]["script"]
    if job["mode"] == "story" and job["links"][i] == "frame":
        return m1.attach_start_frame(script, image_count+1)
    return script


def _pipeline(job_id, job):
    story = job["mode"] == "story"
    req = (StoryGenerateRequest if story else GenerateRequest)(**job["request"])
    total, paths = job["total"], list(job["segment_paths"])
    uid = job.get("instance_uuid")
    entries = job.get("cast", [])
    if len(paths) < total:
        # Write before billing, except when the writer itself needs the selected instance.
        needs_writing = req.auto_plan if story else not req.script.strip()
        if not job.get("plans") and (not needs_writing or writer.provider() != "autodl"):
            _make_plans(job_id, job, req, entries)
        _save(job_id, status="booting", message="正在确认实例状态")
        if uid:
            url = _resume_url(uid, job)
        else:
            result = _select(
                on_target=lambda value, confirmed: _save(
                    job_id, observed=True, startup_target=value, startup_confirmed=confirmed,
                    message="等待目标实例的视频服务就绪" if confirmed else "开机响应不确定，请核对控制台"),
                on_wait=lambda message: _save(job_id, message=message))
            uid, url = result["uuid"], result["comfyui_url"]
            _save(job_id, observed=True, instance_uuid=uid, direct_id=_url_hash(url) if uid == "direct" else None)
        if not job.get("plans"):
            _make_plans(job_id, job, req, entries, uid)
        if uid == "direct":
            writer.shutdown_local()
        client = m3.ComfyUIClient(url)
        if story and not job.get("links"):
            links = _links(req)
            if "motion" in links or "auto" in links:
                available = m3.supports_motion(client)
                if "motion" in links and not available:
                    raise ValueError("服务缺少 H3 运动衔接节点，未提交。可改用尾帧衔接。")
                strategy = ("motion" if available else "frame" if
                            m3.frame_available(sum(c["picture"] is not None for c in entries)) else "cut")
                links = _links(req, strategy)
            _save(job_id, links=links)

    for i in range(len(paths), total):
        pid = job.get("prompt_id")
        path = str(Path(config.OUTPUTS_DIR) / f"{job_id}_seg{i+1:02d}.mp4")
        if not pid and job.get("submitting"):
            if not job.get("client_id"):
                raise m3.SubmissionUnknown("无法确认旧任务编号，请手动检查队列")
            pid = client.find_submission(job["client_id"])
            _save(job_id, observed=True, prompt_id=pid, prompt_ids=job["prompt_ids"] + [pid],
                  submitting=False, recovered=job.get("recovered", []) + [i+1])
        if not pid:
            template = m3.load_workflow_template()
            if job.get("workflow_id") and profiles.signature(template, m3._bindings()) != job["workflow_id"]:
                raise ValueError("工作流已改变，未提交新分段。请恢复原模板及映射再继续。")
            if "uploaded" not in job:
                _save(job_id, status="uploading", message="正在核对画幅和参考图")
                current, local = _check_inputs(req)
                if entries != current:
                    raise ValueError("排队期间角色或参考图已修改，未提交")
                ratio = client.resolve_aspect(req.aspect_ratio)
                client.validate_lengths([plan["duration_sec"] for plan in job["plans"][i:]])
                models = profiles.resolve_wan_models(template, client) if profiles.selected() == "wan22" else {}
                images = [m3.upload_image_to_server(client, p) for p in local]
                _save(job_id, uploaded=images, ratio=ratio, models=models)
            images = list(job["uploaded"])
            plan = job["plans"][i]
            script = plan["script"]
            if story and job["links"][i] == "frame":
                _save(job_id, status="uploading", message=f"将第 {i} 段的尾帧带入下一镜")
                frame_path = module4.end_frame(paths[-1])
                frame = m3.upload_image_to_server(client, frame_path)
                if profiles.selected() == "wan22":
                    images = [frame]
                else:
                    images.append(frame)
                    script = m1.attach_start_frame(script, len(images))
            item = m2.build_item(script, plan["duration_sec"], images)
            item.update(aspect_ratio=job["ratio"], quality=req.quality, seed=job.get("seed", 1) + i)
            item["models"] = job.get("models", {})
            workflow = m3.inject_prompt(template, item)
            if story:
                links = job["links"]
                workflow = m3.with_motion(workflow, job_id, i, load=links[i] == "motion",
                                          save=i+1 < total and links[i+1] == "motion")
            marker = uuid.uuid4().hex
            _save(job_id, status="generating", submitting=True, client_id=marker,
                  current_prompt=script, message=f"正在提交第 {i+1}/{total} 段")
            recovered = []
            try:
                pid = client._post_prompt(workflow, client_id=marker)
            except m3.SubmissionUnknown:
                # The original request may already be running. Only read the queue/history.
                _save(job_id, message=f"第 {i+1} 段回执中断，正按原编号核对，不会重发")
                pid = client.find_submission(marker)
                recovered = [i+1]
            _save(job_id, observed=True, prompt_id=pid, prompt_ids=job["prompt_ids"] + [pid],
                  submitting=False, recovered=job.get("recovered", []) + recovered)
        _save(job_id, status="generating", message=f"GPU 生成与下载 · 第 {i+1}/{total} 段")
        client.resume_one(pid, path)
        _store_clip(job_id, job, i, pid, path, paths)
    _finish_video(job_id, job, req, paths)


def _store_clip(job_id, job, i, pid, path, paths, *, verified=None):
    clip = (verified or module4.inspect_clip(path)).copy()
    paths.append(path)
    subs = list(job["subs"])
    subs[i] = dict(subs[i], status="done", message="完成", output_path=path)
    clip.update(prompt_id=pid, prompt=job.get("current_prompt", ""))
    _save(job_id, segment_paths=list(paths), subs=subs, prompt_id=None,
          clips=job.get("clips", []) + [clip])


def _finish_video(job_id, job, req, paths):
    story, total = job["mode"] == "story", job["total"]
    output = paths[-1]
    if story or (req.exact_aspect and total == 1):
        _save(job_id, status="compositing", message="原片已保存，正在本地合成")
        label = "故事" if story else "单片"
        output = module4.concat_shots(paths, str(Path(config.FINAL_DIR) / f"{label}_{job_id}.mp4"),
                                      ratio=req.aspect_ratio if req.exact_aspect else None,
                                      clips=job.get("clips"))
        stats = module4.inspect_clip(output)
    else:
        stats = job["clips"][-1].copy()
    stats.pop("prompt", None)
    message = "成片已保存"
    if not module4.matches_aspect(stats, req.aspect_ratio):
        message += "，实际画幅与选择有差异，请核对"
    _save(job_id, status="done", message=message, output_path=output, media=stats,
          completed_at=time.time())


@app.get("/api/jobs")
def job_history():
    """Local, newest first. URLs for private media use the job identifier, never a client path."""
    with _jobs_lock:
        rows = sorted(_jobs.items(), key=lambda pair: pair[1].get("started_at", 0), reverse=True)
        return {"jobs": [{
            "job_id": key, "status": job["status"], "mode": job["mode"],
            "hosted_quote": job.get("hosted_quote"), "libtv": job["request"].get("video_backend")=="libtv",
            "direct": job.get("instance_uuid") == "direct",
            "roles": [c["name"] for c in job.get("cast", []) if c.get("name") and c.get("kind") == "char"],
            "started_at": job["started_at"], "total": job["total"],
            "completed": len(job.get("segment_paths", [])), "media": job.get("media"),
            "soundtrack_count": len(job.get("soundtracks", [])),
            "title": (job.get("display_title") or job.get("story", {}).get("story_title") or job["request"].get("outline") or
                      job["request"].get("theme") or job["themes"][0])[:100]
        } for key, job in rows[:100]]}


class Title(BaseModel):
    title: str = Field(min_length=1, max_length=80)


@app.put("/api/jobs/{job_id}/title")
def update_title(job_id: str, req: Title):
    with _jobs_lock:
        if job_id not in _jobs:
            raise HTTPException(404, "任务不存在")
        title = " ".join(req.title.split())
        if not title:
            raise HTTPException(400, "请填写作品名")
        _save(job_id, display_title=title)
        return {"title": title}


@app.get("/api/generate/{job_id}")
def generate_status(job_id: str):
    with _jobs_lock:
        job = _jobs.get(job_id)
        if not job:
            raise HTTPException(404, "任务不存在")
        return {**job["request"], **{k: v for k, v in job.items() if k != "request"},
                "cast_id": cast.fingerprint(job["cast"]) if job.get("cast") else "",
                "chapter_starts": (module4.chapter_starts(job.get("clips"), job.get("media"))
                                   if job.get("mode") == "story" and job.get("status") == "done" else []),
                "can_retry_start": _can_restart(job)}


def _video_file(path):
    if not path:
        raise HTTPException(404, "视频尚未就绪")
    file = Path(path)
    if (file.resolve().parent not in {Path(config.OUTPUTS_DIR).resolve(), Path(config.FINAL_DIR).resolve()}
            or file.suffix.lower() != ".mp4" or not file.is_file() or file.is_symlink()):
        raise HTTPException(404, "未找到本机视频，请检查原片和成片目录")
    return FileResponse(file, media_type="video/mp4")


@app.post("/api/generate/{job_id}/soundtrack")
def soundtrack(job_id: str, file: UploadFile = File(...)):
    """Perform a local-only edit. Preserve the source and every previous edition."""
    with _jobs_lock:
        job = _jobs.get(job_id)
        if not job or job["status"] != "done":
            raise HTTPException(409, "成片就绪后才能更换配乐")
        source = _video_file(job.get("output_path")).path
    suffix = Path(file.filename or "").suffix.lower()
    if suffix not in module4.AUDIO_FORMATS:
        raise HTTPException(400, "请选择 WAV、MP3、M4A 或 FLAC 音频")
    try:
        with _postproduction, tempfile.TemporaryDirectory(dir=config.UPLOAD_DIR) as tmp:
            track = Path(tmp) / ("audio" + suffix)
            _save_upload(file, track, audio=True)
            key = hashlib.sha256(track.read_bytes()).hexdigest()
            with _jobs_lock:
                existing = next((s for s in job.get("soundtracks", []) if s["sha256"] == key), None)
                if existing and Path(existing["path"]).is_file():
                    return existing
            edition = uuid.uuid4().hex
            target = Path(config.FINAL_DIR) / f"配乐_{job_id}_{edition}.mp4"
            stats = module4.replace_audio(source, track, target)
            with _jobs_lock:
                record = {"id": edition, "path": str(target), "media": stats, "sha256": key}
                _save(job_id, soundtracks=[*job.get("soundtracks", []), record])
        return record
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    except OSError as e:
        raise HTTPException(500, "本地配乐保存失败，请检查磁盘空间和写入权限") from e


@app.get("/api/video/{job_id}")
def download_video(job_id: str, index: int = None, edition: str = ""):
    """下载/预览成片。批量任务可用 ?index=N 指定子任务（0 起），默认取最后完成的。"""
    with _jobs_lock:
        job = _jobs.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="任务不存在")

    path = None
    if edition:
        if index is not None:
            raise HTTPException(400, "配乐版不提供分段索引")
        path = next((s["path"] for s in job.get("soundtracks", []) if s["id"] == edition), None)
    elif index is not None:
        subs = job.get("subs") or []
        if 0 <= index < len(subs):
            path = subs[index]["output_path"]
    else:
        path = job.get("output_path")

    if not path or not os.path.exists(path):
        raise HTTPException(status_code=404, detail="成片尚未就绪")
    return _video_file(path)


@app.get("/api/story/segment/{job_id}")
def story_segment_video(job_id: str, index: int = 0):
    """故事模式：下载/预览某一段的独立视频（index 从 0 起）。"""
    with _jobs_lock:
        job = _jobs.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="任务不存在")

    seg_paths = job.get("segment_paths") or []
    if index < 0 or index >= len(seg_paths):
        raise HTTPException(status_code=404, detail="该分段视频尚未就绪")
    path = seg_paths[index]
    if not os.path.exists(path):
        raise HTTPException(status_code=404, detail="分段文件不存在")
    return _video_file(path)


# ============ 前端页面托管 ============
@app.get("/")
def index():
    return FileResponse(os.path.join(config.PROJECT_DIR, "static", "index.html"))


# 静态资源（js/css）
static_dir = os.path.join(config.PROJECT_DIR, "static")
if os.path.isdir(static_dir):
    app.mount("/static", StaticFiles(directory=static_dir), name="static")


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8000)
