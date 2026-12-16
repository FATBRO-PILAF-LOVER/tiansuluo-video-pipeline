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
import time
import threading
import uuid
import json
from pathlib import Path
from typing import Literal
import shutil

from fastapi import FastAPI, HTTPException, UploadFile, File, Form
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

import config
import autodl_control as ac
import module1_编剧 as m1
import module2_提示词转换 as m2
import module3_生成 as m3
import module4_拼接 as module4
import character_lib as clib

app = FastAPI(title="天素罗视频流水线", version="2.0.0-rc.1")


# 单进程运行。启动选择串行，关机与登记新任务互斥。
_selection = threading.Lock()
_writer = threading.Lock()
_jobs_lock = threading.RLock()
_jobs = {}
_active_instance_uuid = None
_owned = False
_pending = False
_closing = False


def _remember_start(uid, confirmed):
    global _active_instance_uuid, _owned, _pending, _closing
    _active_instance_uuid, _owned, _pending, _closing = uid, confirmed, not confirmed, False


def _select(allow_start=True):
    global _active_instance_uuid, _owned, _pending, _closing
    with _selection:
        client = ac.AutoDLClient()
        uid = _active_instance_uuid
        if uid:
            status = client.get_status(uid)
            if status not in ("stopped", "shutdown"):
                if _closing:
                    raise RuntimeError("上次关机尚未确认，请稍后刷新")
                if _pending and status != "running":
                    raise RuntimeError("上次开机结果待确认，请检查控制台")
                url = client.wait_ready(uid, timeout=600)
                _pending = False
                return {"uuid": uid, "comfyui_url": url, "started_here": _owned}
            if _pending or _protected(uid):
                raise RuntimeError("上次开机或任务未确认，暂停自动开机，请检查控制台")
            _active_instance_uuid, _owned, _closing = None, False, False
        result = client.pick_available_instance(allow_start=allow_start, on_start=_remember_start)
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
        self._lock = threading.RLock()

    def beat(self):
        """记录一次心跳（前端调用）。"""
        with self._lock:
            self._last_beat = time.monotonic()

    def start(self):
        """启动后台检查线程。"""
        if self._thread and self._thread.is_alive():
            return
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
            if _protected(uid) and not acknowledge:
                raise ValueError("存在待取回或提交结果未知的任务，请先核对")
            client = ac.AutoDLClient()
            state = client.get_status(uid)
            if state in ("shutdown", "stopped"):
                _active_instance_uuid, _owned, _pending, _closing = None, False, False, False
                return {"status": "stopped", "instance_uuid": uid}
            if state != "running" or _closing:
                raise ValueError("实例状态变化中，请稍后刷新并确认")
            if not m3.ComfyUIClient(client.get_comfyui_url(uid)).queue_idle():
                raise ValueError("远端队列有任务或状态不明，暂不关机")
            client.power_off(uid)
            if acknowledge:
                with _jobs_lock:
                    for jid, job in _jobs.items():
                        if job.get("instance_uuid") == uid and job["status"] in ("paused", "unknown"):
                            _save(jid, released=True)
            _closing = True
            _owned = False
            return {"status": "shutting_down", "instance_uuid": uid}

    def _loop(self):
        while True:
            time.sleep(self.CHECK_INTERVAL)
            try:
                self.shutdown(automatic=True)
            except Exception as exc:
                print(f"[watchdog] 暂未关机，{type(exc).__name__}")


watchdog = Watchdog()


class VideoRequest(BaseModel):
    request_id: str = Field(default="", pattern="^[a-f0-9]{32}$|^$")
    ref_images: list[dict] = Field(default_factory=list, max_length=config.REF_IMAGE_MAX)
    ref_audios: list = Field(default_factory=list)
    aspect_ratio: Literal["9:16", "16:9", "1:1"] = "9:16"


class GenerateRequest(VideoRequest):
    theme: str = ""
    themes: list[str] = Field(default_factory=list)
    script: str = ""
    duration_sec: int | None = Field(default=None, ge=1, le=config.TOTAL_DURATION_MAX)


class StoryGenerateRequest(VideoRequest):
    outline: str = ""
    segments: list[dict]


class ReferenceHints(BaseModel):
    ref_image_count: int = Field(default=0, ge=0, le=config.REF_IMAGE_MAX)
    kinds: list[Literal["char", "env"]] = Field(default_factory=list, max_length=config.REF_IMAGE_MAX)


class OptimizeRequest(ReferenceHints):
    theme: str
    duration_sec: int | None = Field(default=None, ge=15, le=24)


class StoryOptimizeRequest(ReferenceHints):
    outline: str


def _get_autodl_client():
    """获取 AutoDL 客户端，token 无效时抛出友好错误。"""
    try:
        return ac.AutoDLClient()
    except RuntimeError as e:
        raise HTTPException(status_code=400, detail=str(e))


def _instance_status(client, uuid_):
    """查实例状态，容错返回字符串。"""
    try:
        return client.get_status(uuid_)
    except Exception as e:
        return "unknown"


# ============ 生命周期 ============
@app.on_event("startup")
async def startup():
    config.ensure_dirs()
    _restore_jobs()
    watchdog.start()
    print("[server] 已启动，看门狗已就绪")


# ============ 实例控制接口 ============
@app.get("/api/instance/status")
def instance_status():
    client = _get_autodl_client()
    pool = [{"uuid": p["uuid"], "status": _instance_status(client, p["uuid"]),
             "priority": p.get("priority", 0), "region": p.get("region", ""),
             "gpu_spec": p.get("gpu_spec", "")} for p in client.get_pool()]
    global _owned, _closing
    uid = _active_instance_uuid
    state = next((p["status"] for p in pool if p["uuid"] == uid), "unknown" if uid else "stopped")
    if uid and state in ("stopped", "shutdown"):
        with watchdog._lock:
            if not watchdog._active_jobs and uid == _active_instance_uuid:
                _owned = _closing = False
    if _closing and state == "running":
        state = "shutting_down"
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
                        ac.AutoDLClient().get_status(checked_stopped) not in ("shutdown", "stopped")):
                    raise RuntimeError("实例状态已变化，请再次核对")
                _pending = False
        result = _select()
        return {**result, "status": "running", "instance_uuid": result["uuid"]}
    except Exception as e:
        raise HTTPException(502, _error(e)) from e
    finally:
        watchdog.job_finished()


@app.post("/api/instance/power_off")
def instance_power_off(instance_uuid: str, acknowledge: bool = False):
    try:
        return watchdog.shutdown(instance_uuid, acknowledge=acknowledge)
    except ValueError as e:
        raise HTTPException(409, str(e)) from e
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
        full = os.path.join(config.CHARACTER_LIB_DIR, folder)
        if not os.path.isdir(full):
            raise ValueError("角色不存在")
        # 校验扩展名
        ext = os.path.splitext(file.filename or "")[1].lower()
        if ext not in (".png", ".jpg", ".jpeg", ".webp", ".bmp"):
            raise ValueError("仅支持 png/jpg/jpeg/webp/bmp 图片")
        safe_name = f"{uuid.uuid4().hex}{ext}"
        dest = os.path.join(full, safe_name)
        with open(dest, "wb") as f:
            shutil.copyfileobj(file.file, f)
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
async def upload_ref(file: UploadFile = File(...), kind: str = Form("char")):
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
        with open(dest, "wb") as f:
            shutil.copyfileobj(file.file, f)
        return {"filename": safe_name, "kind": kind}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"上传失败: {e}")


@app.get("/api/upload/{filename}")
def get_upload(filename: str):
    """预览本地已上传的参考图。"""
    path = os.path.join(config.UPLOAD_DIR, filename)
    if not os.path.exists(path):
        raise HTTPException(status_code=404, detail="文件不存在")
    return FileResponse(path)


# ============ LLM 优化接口（两段式第一步）============
def _error(exc):
    if isinstance(exc, (RuntimeError, ValueError, TimeoutError, FileNotFoundError)):
        return str(exc)[:320]
    return f"连接或处理失败（{type(exc).__name__}），请检查目标实例及对应服务"


def _write_script(req, story=False):
    text = (req.outline if story else req.theme).strip()
    if not text or (req.kinds and len(req.kinds) != req.ref_image_count):
        raise HTTPException(400, "请检查主题及参考图数量")
    watchdog.job_started()
    try:
        with _writer:
            uid = None if config.LLM_BASE_URL else _select(allow_start=False)["uuid"]
            kwargs = dict(kinds=req.kinds, ref_image_count=req.ref_image_count, instance_uuid=uid)
            if story:
                return m1.generate_story_segments(text, **kwargs)
            script = m1.generate_script(text, duration=req.duration_sec, **kwargs)
            return {**m1.parse_script_to_segments(script), "saved_path": m1.save_script(script)}
    except Exception as e:
        raise HTTPException(502, f"编剧失败，{_error(e)}。单段可用原文直接生成。") from e
    finally:
        watchdog.job_finished()


@app.post("/api/optimize")
def optimize(req: OptimizeRequest):
    return _write_script(req)


@app.post("/api/story/optimize")
def story_optimize(req: StoryOptimizeRequest):
    return _write_script(req, story=True)


def _reference_paths(req):
    if req.ref_audios:
        raise ValueError("参考音频暂未接入，请移除后提交")
    if sum(r.get("kind") == "env" for r in req.ref_images) > config.ENV_IMAGE_MAX:
        raise ValueError("环境图最多两张")
    paths = []
    for ref in req.ref_images:
        image, folder = ref.get("image"), ref.get("folder") or ""
        if (not isinstance(image, str) or not isinstance(folder, str)
                or ref.get("kind", "char") not in ("char", "env")
                or any(Path(n).name != n or n in (".", "..") for n in (image, folder))
                or Path(image).suffix.lower() not in (".png", ".jpeg", ".jpg", ".webp", ".bmp")):
            raise ValueError("参考图名称或类型无效")
        roots = [config.CHARACTER_LIB_DIR] if folder else [config.UPLOAD_DIR, config.REFS_DIR]
        for root in roots:
            path = (Path(root) / folder / image).resolve()
            if path.is_relative_to(Path(root).resolve()) and path.is_file():
                paths.append(str(path))
                break
        else:
            raise ValueError(f"找不到参考图 {image}，请重新选择")
    return paths


def _checkpoint(job_id):
    return Path(config.LOGS_DIR) / f"job_{job_id}.json"


def _save(job_id, **changes):
    # 同一目录原子替换。只在本机保存用于恢复的请求和执行进度。
    with _jobs_lock:
        job = _jobs[job_id]
        job.update(changes)
        path = _checkpoint(job_id)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(job, ensure_ascii=False), encoding="utf8")
        tmp.replace(path)


def _restore_jobs():
    for path in Path(config.LOGS_DIR).glob("job_*.json"):
        job_id = path.stem[4:]
        try:
            job = json.loads(path.read_text(encoding="utf8"))
            if job["status"] not in ("failed", "done", "paused", "unknown"):
                if job.get("prompt_id") or len(job["segment_paths"]) == job["total"]:
                    job.update(status="paused", message="服务已重启，可继续取回原任务")
                elif job.get("submitting"):
                    job.update(status="unknown", message="提交结果未确认，请核对原实例队列和历史")
                else:
                    job.update(status="failed", message="本地服务曾中断，请核对已完成分段及计费状态")
            _jobs[job_id] = job
        except (OSError, ValueError, KeyError, TypeError):
            print(f"[恢复] 记录无法读取，请核对 {path.name}")


def _launch(job_id):
    watchdog.job_started()
    try:
        threading.Thread(target=_worker, args=(job_id,), daemon=True).start()
    except Exception:
        watchdog.job_finished()
        _save(job_id, status="paused" if _jobs[job_id].get("prompt_id") else "failed",
              message="后台线程启动失败")
        raise


def _enqueue(req, story):
    job_id = req.request_id or uuid.uuid4().hex
    body = req.model_dump()
    with watchdog._lock, _jobs_lock:
        if job_id in _jobs:
            job = _jobs[job_id]
            if job["request"] != body:
                raise HTTPException(409, "请求编号已用于其他内容")
            return {"job_id": job_id, "status": job["status"], "total": job["total"]}
        try:
            _reference_paths(req)
            m3.media_inputs(m3.load_workflow_template())
            if story:
                m1.validate_segments(req.segments)
                module4._ffmpeg_path()
                themes = [s.get("summary", "") for s in req.segments]
            else:
                themes = [req.theme] if req.theme.strip() else [t for t in req.themes if t.strip()]
                if not themes:
                    raise ValueError("主题不能为空")
        except (ValueError, FileNotFoundError) as e:
            raise HTTPException(400, str(e)) from e
        _jobs[job_id] = {}
        _save(job_id, status="queued", request=body, mode="story" if story else "single",
              total=len(themes), themes=themes, started_at=time.time(), message="已排队",
              subs=[dict(index=i, theme=t, status="queued", output_path=None)
                    for i, t in enumerate(themes)], segment_paths=[], prompt_ids=[],
              prompt_id=None, output_path=None)
        _launch(job_id)
    return {"job_id": job_id, "status": "queued", "total": len(themes)}


@app.post("/api/story/generate")
def story_generate(req: StoryGenerateRequest):
    return _enqueue(req, True)


@app.post("/api/generate")
def generate(req: GenerateRequest):
    return _enqueue(req, False)


@app.post("/api/generate/{job_id}/resume")
def resume(job_id: str):
    with watchdog._lock, _jobs_lock:
        if job_id not in _jobs or _jobs[job_id]["status"] != "paused":
            raise HTTPException(409, "任务不可恢复或已在处理中")
        _save(job_id, status="queued", released=False, message="正在恢复原任务")
        _launch(job_id)
    return {"job_id": job_id}


@app.post("/api/generate/{job_id}/release")
def release(job_id: str):
    """确认已在远端核对后，解除这一任务的关机保护。保留历史记录。"""
    with watchdog._lock, _jobs_lock:
        job = _jobs.get(job_id)
        if not job or job["status"] not in ("paused", "unknown"):
            raise HTTPException(409, "仅可解除已暂停或未确认的任务")
        _save(job_id, released=True)
        watchdog.beat()
    return {"job_id": job_id, "released": True}


def _worker(job_id):
    job = _jobs[job_id]
    try:
        _pipeline(job_id, job)
    except Exception as e:
        if isinstance(e, m3.SubmissionUnknown) or (job.get("submitting") and not isinstance(e, m3.GenerationFailed)):
            status = "unknown"
        elif not isinstance(e, m3.GenerationFailed) and (
                job.get("prompt_id") or len(job["segment_paths"]) == job["total"]):
            status = "paused"
        else:
            status = "failed"
        _save(job_id, status=status, message=_error(e),
              released=(len(job["segment_paths"]) == job["total"]))
    finally:
        watchdog.job_finished()


def _pipeline(job_id, job):
    story = job["mode"] == "story"
    req = (StoryGenerateRequest if story else GenerateRequest)(**job["request"])
    total, paths = job["total"], list(job["segment_paths"])
    uid = job.get("instance_uuid")
    if len(paths) < total:
        _save(job_id, status="booting", message="正在确认实例状态")
        if uid:
            # 恢复只能连接原实例，不重新开机，也不重新选择其他卡。
            cloud = ac.AutoDLClient()
            if cloud.get_status(uid) != "running":
                raise RuntimeError("原实例未运行，未自动开机，请核对控制台")
            url = cloud.probe(uid)
        else:
            result = _select()
            uid, url = result["uuid"], result["comfyui_url"]
            _save(job_id, instance_uuid=uid)
        client = m3.ComfyUIClient(url)

    for i in range(len(paths), total):
        pid = job.get("prompt_id")
        path = str(Path(config.OUTPUTS_DIR) / f"{job_id}_seg{i+1:02d}.mp4")
        if not pid:
            if "uploaded" not in job:
                _save(job_id, status="uploading", message="正在核对画幅和参考图")
                ratio = client.resolve_aspect(req.aspect_ratio)
                images = [m3.upload_image_to_server(client, p) for p in _reference_paths(req)]
                _save(job_id, uploaded=images, ratio=ratio)
            if story:
                seg = req.segments[i]
                script, duration = seg["prompt"], seg["duration_sec"]
            else:
                script = req.script
                if not script.strip():
                    _save(job_id, status="writing", message="正在编剧")
                    with _writer:
                        script = m1.generate_script(job["themes"][i], len(job["uploaded"]),
                            instance_uuid=uid, kinds=[r.get("kind", "char") for r in req.ref_images],
                            duration=req.duration_sec)
                duration = req.duration_sec or m1.parse_script_to_segments(script)["duration_sec"]
            item = m2.build_item(script, duration, job["uploaded"])
            workflow = m3.inject_prompt(m3.load_workflow_template(), dict(item, aspect_ratio=job["ratio"]))
            _save(job_id, status="generating", submitting=True, message=f"正在提交第 {i+1}/{total} 段")
            pid = client._post_prompt(workflow)
            _save(job_id, prompt_id=pid, prompt_ids=job["prompt_ids"] + [pid], submitting=False)
        _save(job_id, status="generating", message=f"正在取回第 {i+1}/{total} 段")
        client.resume_one(pid, path)
        paths.append(path)
        subs = list(job["subs"])
        subs[i] = dict(subs[i], status="done", message="完成", output_path=path)
        _save(job_id, segment_paths=list(paths), subs=subs, prompt_id=None)
    output = paths[-1]
    if story:
        _save(job_id, status="compositing", message="分段已保存，正在本地拼接")
        output = module4.concat_shots(paths, str(Path(config.FINAL_DIR) / f"故事_{job_id}.mp4"))
    _save(job_id, status="done", message="成片已保存", output_path=output)


@app.get("/api/generate/{job_id}")
def generate_status(job_id: str):
    with _jobs_lock:
        job = _jobs.get(job_id)
        if not job:
            raise HTTPException(404, "任务不存在")
        return {**job["request"], **{k: v for k, v in job.items() if k != "request"}}


@app.get("/api/video/{job_id}")
def download_video(job_id: str, index: int = None):
    """下载/预览成片。批量任务可用 ?index=N 指定子任务（0 起），默认取最后完成的。"""
    with _jobs_lock:
        job = _jobs.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="任务不存在")

    path = None
    if index is not None:
        subs = job.get("subs") or []
        if 0 <= index < len(subs):
            path = subs[index]["output_path"]
    else:
        path = job.get("output_path")

    if not path or not os.path.exists(path):
        raise HTTPException(status_code=404, detail="成片尚未就绪")
    return FileResponse(path, media_type="video/mp4")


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
    return FileResponse(path, media_type="video/mp4")


# ============ 前端页面托管 ============
@app.get("/")
def index():
    return FileResponse(os.path.join(config.BASE_DIR, "static", "index.html"))


# 静态资源（js/css）
static_dir = os.path.join(config.BASE_DIR, "static")
if os.path.isdir(static_dir):
    app.mount("/static", StaticFiles(directory=static_dir), name="static")


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8000)
