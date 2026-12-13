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
import traceback
import shutil

from fastapi import FastAPI, HTTPException, UploadFile, File, Form
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

import config
import autodl_control as ac
import module1_编剧 as m1
import module2_提示词转换 as m2
import module3_生成 as m3
import module4_拼接 as module4
import character_lib as clib

app = FastAPI(title="天素罗视频流水线", version="0.3.0")


def _ensure_llm_ready():
    """确保编剧 LLM 服务可用。

    实例池切换后，选中的实例可能尚未部署 LLM 服务（例如切到备卡/新实例）。
    这里做「检测 → 必要时部署」兜底：
    1. 若已显式配置 LLM_BASE_URL，直接返回（用户自管 LLM）
    2. 尝试走 SSH 隧道探测本机 8001 是否有 LLM 响应
    3. 不可用则调用 deploy_llm.main() 一键部署（幂等，复用镜像内置 GGUF）
    """
    import socket as _socket

    # 显式配置了 LLM 地址则跳过
    if config.LLM_BASE_URL:
        return

    def _local_llm_alive():
        s = _socket.socket()
        s.settimeout(1)
        try:
            s.connect(("127.0.0.1", config.LLM_LOCAL_PORT))
            s.close()
            return True
        except Exception:
            return False

    # 隧道端口已通 → 认为 LLM 可达（生成时 module1 会再真实调用验证）
    if _local_llm_alive():
        return

    # 否则尝试部署（deploy_llm 内部会动态取当前实例池选中实例的 SSH 信息）
    print("[pipeline] LLM 未就绪，尝试自动部署编剧 LLM ...")
    import deploy_llm
    try:
        deploy_llm.main()
        print("[pipeline] LLM 部署完成")
    except Exception as e:
        print(f"[pipeline] LLM 部署失败（继续尝试，编剧时若失败会报错）: {e}")


# ============ 看门狗（自动关机）============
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
        self._shutting_down = False
        self._thread = None
        self._lock = threading.Lock()

    def beat(self):
        """记录一次心跳（前端调用）。"""
        with self._lock:
            self._last_beat = time.time()

    def start(self):
        """启动后台检查线程。"""
        if self._thread and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def set_enabled(self, enabled: bool):
        with self._lock:
            self._enabled = enabled

    def idle_seconds(self) -> float:
        """距上次心跳已过去多少秒。"""
        if self._last_beat == 0:
            return 0.0
        return time.time() - self._last_beat

    def _loop(self):
        while True:
            time.sleep(self.CHECK_INTERVAL)
            try:
                with self._lock:
                    if not self._enabled:
                        continue
                    if self._last_beat == 0:
                        # 服务刚启动还没心跳，不关机
                        continue
                    idle = time.time() - self._last_beat
                if idle > self.TIMEOUT and not self._shutting_down:
                    self._shutting_down = True
                    print(f"[watchdog] 心跳超时（{idle:.0f}s），自动关机...")
                    try:
                        client = ac.AutoDLClient()
                        # 关掉实例池里所有 running 的实例（主备都关，避免漏关扣费）
                        for inst in client.get_pool():
                            uuid_ = inst.get("uuid")
                            if not uuid_:
                                continue
                            try:
                                st = client.get_status(uuid_)
                                if st in ("running", "starting", "shutting_down"):
                                    client.power_off(uuid_)
                            except Exception as e:
                                print(f"[watchdog] 关机 {uuid_} 失败: {e}")
                        print("[watchdog] 自动关机成功")
                    except Exception as e:
                        print(f"[watchdog] 自动关机失败: {e}")
                    finally:
                        self._shutting_down = False
            except Exception as e:
                print(f"[watchdog] 检查异常: {e}")


watchdog = Watchdog()


# ============ 请求模型 ============
class RefImageItem(BaseModel):
    """一个参考图槽位：{ kind: "char"|"env", image: 服务器文件名 }。"""
    kind: str = "char"          # char=角色, env=环境
    image: str = ""             # 已上传到服务器/本地的文件名


class AudioRefItem(BaseModel):
    """一个参考音频：{ file: 文件名, usage: "voice"|"original"|"music" }。"""
    file: str = ""
    usage: str = "voice"        # voice=音色, original=原声, music=音乐（实验性）


class GenerateRequest(BaseModel):
    theme: str = ""             # 创作主题
    themes: list = []           # 批量（向后兼容，一行一个）
    ref_images: list = []       # 参考图槽位列表 [RefImageItem]（新前端）
    ref_audios: list = []       # 参考音频 [AudioRefItem]（实验性）
    script: str = ""            # 已审阅确认的剧本（两段式：确认后再提交，跳过编剧）


class OptimizeRequest(BaseModel):
    theme: str = ""             # 创作主题
    ref_image_count: int = 0    # 参考图数量（用于 <Picture N> 绑定提示）


class StoryOptimizeRequest(BaseModel):
    outline: str = ""           # 故事大纲
    ref_image_count: int = 0    # 参考图数量


class StorySegment(BaseModel):
    """故事模式里的一段（LLM 拆段后，前端可修改 summary/prompt 再提交）。"""
    id: int = 0
    duration_sec: int = 6
    summary: str = ""
    prompt: str = ""


class StoryGenerateRequest(BaseModel):
    outline: str = ""                       # 故事大纲
    segments: list = []                     # 已审阅（可修改）的分段列表 [StorySegment]
    ref_images: list = []                   # 参考图槽位 [RefImageItem]
    ref_audios: list = []                   # 参考音频 [AudioRefItem]（实验性）


class _SubJob:
    """批量任务里的单个子任务状态。"""
    __slots__ = ("index", "theme", "status", "message", "output_path")
    def __init__(self, index, theme):
        self.index = index
        self.theme = theme
        self.status = "queued"
        self.message = "已排队"
        self.output_path = None
    def to_dict(self):
        return {
            "index": self.index, "theme": self.theme, "status": self.status,
            "message": self.message, "output_path": self.output_path,
        }


# ============ 状态存储（简单内存态，单用户足够）============
_jobs = {}          # job_id -> {status, theme, script, message, output_path, ...}
_jobs_lock = threading.Lock()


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
        return f"error: {e}"


# ============ 生命周期 ============
@app.on_event("startup")
async def startup():
    config.ensure_dirs()
    watchdog.start()
    print("[server] 已启动，看门狗已就绪")


# ============ 实例控制接口 ============
@app.get("/api/instance/status")
def instance_status():
    """查实例池状态：返回各实例状态 + 当前是否有可用实例 + 服务地址。"""
    try:
        client = _get_autodl_client()
        # 收集实例池里每个实例的状态
        pool_status = []
        any_running = False
        running_url = None
        running_uuid = None

        for inst in client.get_pool():
            uuid_ = inst.get("uuid")
            if not uuid_:
                continue
            st = _instance_status(client, uuid_)
            item = {
                "uuid": uuid_,
                "gpu_spec": inst.get("gpu_spec", ""),
                "region": inst.get("region", ""),
                "priority": inst.get("priority", 0),
                "status": st,
            }
            if st == "running":
                any_running = True
                running_uuid = running_uuid or uuid_
                if running_url is None:
                    try:
                        running_url = client.get_comfyui_url(uuid_)
                    except Exception:
                        running_url = None
            pool_status.append(item)

        return {
            "status": "running" if any_running else "stopped",
            "any_running": any_running,
            "comfyui_url": running_url,
            "instance_uuid": running_uuid,
            "pool": pool_status,
        }
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"查状态失败: {e}")


@app.post("/api/instance/power_on")
def instance_power_on():
    """开机：走实例池（主备切换 + 降级），返回最终选中的实例和最新 ComfyUI 地址。"""
    watchdog.beat()  # 用户主动操作，刷新心跳
    try:
        client = _get_autodl_client()
        # 实例池：按优先级逐个尝试，谁有货就开谁
        result = client.pick_available_instance(timeout=600)
        config.COMFYUI_BASE_URL = result["comfyui_url"]
        return {
            "status": "running",
            "comfyui_url": result["comfyui_url"],
            "instance_uuid": result["uuid"],
            "gpu_spec": result["gpu_spec"],
            "region": result["region"],
            "degraded": result["degraded"],
        }
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"开机失败: {e}")


@app.post("/api/instance/power_off")
def instance_power_off():
    """关机：关掉实例池里所有 running 的实例（避免漏关扣费）。"""
    watchdog.beat()
    try:
        client = _get_autodl_client()
        off_count = 0
        errors = []
        for inst in client.get_pool():
            uuid_ = inst.get("uuid")
            if not uuid_:
                continue
            try:
                st = client.get_status(uuid_)
                if st in ("running", "starting", "shutting_down"):
                    client.power_off(uuid_)
                    off_count += 1
            except Exception as e:
                errors.append(f"{uuid_}: {e}")
        return {"status": "stopped", "off_count": off_count, "errors": errors}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"关机失败: {e}")


# ============ 心跳接口（看门狗）============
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
        safe_name = f"{int(time.time()*1000)}_{file.filename}"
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
        safe_name = f"{prefix}_{int(time.time()*1000)}_{file.filename}"
        dest = os.path.join(config.UPLOAD_DIR, safe_name)
        with open(dest, "wb") as f:
            shutil.copyfileobj(file.file, f)
        return {"filename": safe_name, "kind": kind}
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
@app.post("/api/optimize")
def optimize(req: OptimizeRequest):
    """让编剧 LLM 生成优化后的 Zealman 剧本，返回供前端审阅（不提交生成）。"""
    theme = req.theme.strip()
    if not theme:
        raise HTTPException(status_code=400, detail="主题不能为空")
    watchdog.beat()
    try:
        script = m1.generate_script(theme, ref_image_count=req.ref_image_count)
        meta = m1.parse_script_to_segments(script)
        # 存档
        save_path = m1.save_script(script)
        return {
            "script": script,
            "duration_sec": meta["duration_sec"],
            "subject_count": meta["subject_count"],
            "shot_count": meta["shot_count"],
            "saved_path": save_path,
        }
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"LLM 优化失败: {e}")


# ============ 故事模式：大纲 → 拆段（审阅）============
@app.post("/api/story/optimize")
def story_optimize(req: StoryOptimizeRequest):
    """故事模式第一步：让编剧 LLM 根据大纲拆分成 N 段，返回供前端审阅。

    返回 segments（每段含 summary + 完整 prompt），前端展示后用户可逐段修改，
    确认后调 /api/story/generate 带 segments 提交。
    """
    outline = req.outline.strip()
    if not outline:
        raise HTTPException(status_code=400, detail="故事大纲不能为空")
    watchdog.beat()
    try:
        data = m1.generate_story_segments(outline, ref_image_count=req.ref_image_count)
        return {
            "story_title": data["story_title"],
            "total_segments": data["total_segments"],
            "segments": data["segments"],
        }
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"故事拆段失败: {e}")


# ============ 故事模式：分段生成 + 拼接 ============
@app.post("/api/story/generate")
def story_generate(req: StoryGenerateRequest):
    """故事模式第二步：按 segments 逐个生成视频，再 FFmpeg 拼接成完整成片。

    每个 segment 用其 prompt 独立生成一段视频（可单独重试），
    最后用 module4.concat_shots 拼接，同时保留每段独立视频供下载。
    """
    outline = req.outline.strip()
    segments = req.segments or []
    if not outline and not segments:
        raise HTTPException(status_code=400, detail="故事大纲和分段不能都为空")
    if not segments:
        raise HTTPException(status_code=400, detail="没有可生成的分段，请先做故事拆段")

    watchdog.beat()

    job_id = uuid.uuid4().hex[:12]
    with _jobs_lock:
        _jobs[job_id] = {
            "status": "queued",
            "mode": "story",
            "outline": outline,
            "segments": [s.dict() if hasattr(s, "dict") else s for s in segments],
            "total": len(segments),
            "ref_images": [r.dict() if hasattr(r, "dict") else r for r in req.ref_images],
            "ref_audios": [a.dict() if hasattr(a, "dict") else a for a in req.ref_audios],
            "message": f"已排队（{len(segments)} 段）",
            "output_path": None,
            "segment_paths": [],       # 每段独立视频路径
            "started_at": time.time(),
        }

    t = threading.Thread(target=_run_story_pipeline, args=(job_id, outline, segments, req), daemon=True)
    t.start()

    return {"job_id": job_id, "status": "queued", "total": len(segments)}


def _run_story_pipeline(job_id: str, outline: str, segments: list, req: StoryGenerateRequest):
    """故事流水线：开机一次 → 上传参考图 → 逐段生成 → FFmpeg 拼接 → 保留分段。"""
    def _update(**kw):
        with _jobs_lock:
            _jobs[job_id].update(kw)

    try:
        # 1. 开机（实例池：主备切换 + 降级）
        _update(status="booting", message="正在开机/确认实例状态（实例池自动选择）...")
        client_ac = ac.AutoDLClient()
        result = client_ac.pick_available_instance(timeout=600)
        url = result["comfyui_url"]
        if result.get("degraded"):
            _update(message=f"⚠️ 主力实例无货，已降级到备卡（{result.get('region','')}），实例就绪：{url}")
        else:
            _update(message=f"实例就绪：{url}")
        config.COMFYUI_BASE_URL = url

        # 2. 预热 + 上传参考图
        wf_template = m3.load_workflow_template()
        client_ci = m3.ComfyUIClient(base_url=url)
        _ensure_llm_ready()   # 确保编剧 LLM 就绪（实例池切换时可能需部署）
        _update(status="uploading", message="正在上传参考图...")
        ref_items = [r if isinstance(r, dict) else r.dict() for r in req.ref_images]
        uploaded_images = []
        for ref in ref_items:
            local = _resolve_ref_image_path(ref)
            uploaded_images.append(m3.upload_image_to_server(client_ci, local) if local else "")

        # 3. 逐段生成
        ts = time.strftime("%Y%m%d_%H%M%S")
        seg_paths = []
        total = len(segments)
        for seg in segments:
            seg_id = getattr(seg, "id", 0) if hasattr(seg, "id") else seg.get("id", 0)
            duration = getattr(seg, "duration_sec", 6) if hasattr(seg, "duration_sec") else seg.get("duration_sec", 6)
            prompt = getattr(seg, "prompt", "") if hasattr(seg, "prompt") else seg.get("prompt", "")
            idx = len(seg_paths) + 1

            _update(status="generating",
                    message=f"生成第 {idx}/{total} 段（约 {duration} 秒）...")

            item = m2.build_item(prompt, int(duration), ref_images=uploaded_images)
            wf = m3.inject_prompt(wf_template, item)
            wf = m3.inject_ref_images(wf, item)
            save_path = f"{config.OUTPUTS_DIR}/story_{job_id}_seg{idx:02d}.mp4"
            client_ci.generate_one(wf, save_path)
            seg_paths.append(save_path)
            print(f"[story] job {job_id} 第 {idx}/{total} 段完成 -> {save_path}")

        # 4. 拼接成完整成片（module4）
        _update(status="compositing", message="正在拼接成完整成片...")
        final_path = None
        if len(seg_paths) > 1:
            final_path = module4.concat_shots(seg_paths)
        elif len(seg_paths) == 1:
            final_path = seg_paths[0]   # 只有一段时无需拼接

        _update(status="done", message=f"故事完成（{total} 段已拼接）",
                output_path=final_path, segment_paths=seg_paths)
        print(f"[story] job {job_id} 完成 -> {final_path}")

    except Exception as e:
        traceback.print_exc()
        _update(status="failed", message=f"失败: {e}")
@app.post("/api/generate")
def generate(req: GenerateRequest):
    """提交生成任务（两段式：前端先 /api/optimize 审阅，确认后带 script 提交）。

    支持：
    - 单主题（theme）或批量（themes，向后兼容）
    - 新前端：ref_images 参考图槽位 + ref_audios 参考音频 + script 已审阅剧本
    """
    # 归一化主题列表：优先 themes，否则用 theme（向后兼容）
    themes = [t.strip() for t in req.themes if t and t.strip()] if req.themes else []
    if req.theme and req.theme.strip():
        themes = [req.theme.strip()]
    if not themes:
        raise HTTPException(status_code=400, detail="主题不能为空")

    watchdog.beat()

    job_id = uuid.uuid4().hex[:12]
    subs = [_SubJob(i, t) for i, t in enumerate(themes)]
    with _jobs_lock:
        _jobs[job_id] = {
            "status": "queued",
            "theme": themes[0],
            "themes": themes,
            "subs": subs,
            "total": len(themes),
            "script": req.script or None,
            "ref_images": [r.dict() if hasattr(r, "dict") else r for r in req.ref_images],
            "ref_audios": [a.dict() if hasattr(a, "dict") else a for a in req.ref_audios],
            "message": f"已排队（共 {len(themes)} 个主题）",
            "output_path": None,
            "started_at": time.time(),
        }

    # 后台线程跑流水线
    t = threading.Thread(target=_run_pipeline, args=(job_id, themes, subs, req), daemon=True)
    t.start()

    return {"job_id": job_id, "status": "queued", "total": len(themes)}


def _resolve_ref_image_path(ref: dict) -> str:
    """解析一个参考图槽位到本地绝对路径。

    支持三种来源：
    - uploads/ 目录（前端通过 /api/upload 上传的）
    - 角色仓库（从角色仓库添加的图，存 character_lib）
    - refs/ 目录（老的定妆图）
    """
    image = (ref.get("image") or "").strip()
    if not image:
        return None
    # 若带 folder 字段，说明来自角色仓库
    folder = ref.get("folder")
    if folder:
        path = os.path.join(config.CHARACTER_LIB_DIR, folder, image)
        if os.path.exists(path):
            return path
    # uploads 目录
    up = os.path.join(config.UPLOAD_DIR, image)
    if os.path.exists(up):
        return up
    # refs 目录
    rf = os.path.join(config.REFS_DIR, image)
    if os.path.exists(rf):
        return rf
    return None


def _run_pipeline(job_id: str, themes: list, subs: list, req: GenerateRequest):
    """完整流水线：开机一次 → 逐个主题（编剧/复用剧本→上传参考图→生成→下载）。"""
    def _update(**kw):
        with _jobs_lock:
            _jobs[job_id].update(kw)

    def _sub_update(sub, **kw):
        with _jobs_lock:
            for k, v in kw.items():
                setattr(sub, k, v)
            _jobs[job_id]["subs"] = list(subs)

    url = None
    try:
        # 1. 确保实例开机（实例池：主备切换 + 降级）
        _update(status="booting", message="正在开机/确认实例状态（实例池自动选择）...")
        client_ac = ac.AutoDLClient()
        result = client_ac.pick_available_instance(timeout=600)
        url = result["comfyui_url"]
        if result.get("degraded"):
            _update(message=f"⚠️ 主力实例无货，已降级到备卡（{result.get('region','')}），实例就绪：{url}")
        else:
            _update(message=f"实例就绪：{url}")
        config.COMFYUI_BASE_URL = url

        # 2. 预热：加载 workflow 模板 + 建立 ComfyUI 客户端（复用）
        wf_template = m3.load_workflow_template()
        client_ci = m3.ComfyUIClient(base_url=url)

        # 2.5 确保编剧 LLM 就绪（实例池切到新实例时可能需要部署）
        _ensure_llm_ready()

        # 预先把所有参考图上传到 ComfyUI 服务器（一次性，所有子任务共享）
        _update(status="uploading", message="正在上传参考图...")
        ref_items = [r if isinstance(r, dict) else r.dict() for r in req.ref_images]
        uploaded_images = []   # 服务器端文件名列表（按顺序对应 ref_image_0..8）
        for ref in ref_items:
            local = _resolve_ref_image_path(ref)
            if local:
                server_name = m3.upload_image_to_server(client_ci, local)
                uploaded_images.append(server_name)
            else:
                uploaded_images.append("")

        # 3. 逐个主题生成
        for sub in subs:
            theme = sub.theme

            # 两段式：若前端已审阅确认并传了 script，则复用；否则现场编剧
            if req.script and req.script.strip():
                script = req.script
                meta = m1.parse_script_to_segments(script)
                _sub_update(sub, status="writing", message="使用已确认的剧本")
            else:
                _update(status="writing", message=f"({sub.index+1}/{len(subs)}) 构思剧本：{theme}")
                _sub_update(sub, status="writing", message="构思剧本...")
                script = m1.generate_script(theme, ref_image_count=len(uploaded_images))
                meta = m1.parse_script_to_segments(script)
                _sub_update(sub, status="uploading",
                            message=f"剧本完成（{meta['shot_count']} 镜头，约 {meta['duration_sec']} 秒）")

            item = m2.build_item(script, meta["duration_sec"], ref_images=uploaded_images)

            # 提交生成 + 轮询 + 下载
            _sub_update(sub, status="generating", message="GPU 生成视频中（约数分钟）...")
            wf = m3.inject_prompt(wf_template, item)
            wf = m3.inject_ref_images(wf, item)
            ts = time.strftime("%Y%m%d_%H%M%S")
            save_path = f"{config.OUTPUTS_DIR}/成片_{sub.index+1}_{ts}.mp4"
            client_ci.generate_one(wf, save_path)

            _sub_update(sub, status="done", message="完成", output_path=save_path)
            print(f"[pipeline] job {job_id} 子任务 {sub.index+1} 完成 -> {save_path}")

        # 4. 全部完成
        _update(status="done", message=f"全部完成（{len(subs)} 条）",
                output_path=subs[-1].output_path)
        print(f"[pipeline] job {job_id} 全部完成")

    except Exception as e:
        traceback.print_exc()
        _update(status="failed", message=f"失败: {e}")


@app.get("/api/generate/{job_id}")
def generate_status(job_id: str):
    """查生成任务进度。批量时含 subs 子任务列表。"""
    with _jobs_lock:
        job = _jobs.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="任务不存在")
    # 有任务活动也刷新心跳（前端轮询进度 = 用户还在）
    watchdog.beat()
    # 返回前把 subs（_SubJob 对象）序列化为 dict，避免 FastAPI 序列化失败
    result = dict(job)
    if "subs" in result:
        result["subs"] = [s.to_dict() if hasattr(s, "to_dict") else s
                          for s in result["subs"]]
    return result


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
            path = subs[index].output_path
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
