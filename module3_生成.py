# -*- coding: utf-8 -*-
"""模块 3：批量视频生成 — 对接 AutoDL 上的 ComfyUI（MiniMax H3）

ComfyUI 对外提供标准 HTTP API：
- POST /prompt          提交工作流，返回 {"prompt_id": "..."}
- GET  /history/{id}    查询任务状态，成功后含输出文件
- GET  /view            下载生成的文件

一次提交，按 prompt_id 查询和恢复下载。
"""

from pathlib import Path
from urllib.parse import urlsplit
import copy
import mimetypes
import os
import re
import json
import time
import uuid
import requests

import config
from local_files import publish
import workflow_profiles as profiles


class SubmissionUnknown(RuntimeError):
    """提交结果不明，禁止直接重发。"""


class GenerationFailed(RuntimeError):
    """服务端明确报告运行失败。"""


class ComfyUIClient:
    def __init__(self, base_url=None, token=None):
        # base_url 留空时，运行时通过 AutoDL API 动态获取最新 ComfyUI 地址，
        # 避免 config 里硬编码的地址在实例重启后失效。
        self.base_url = (base_url or config.COMFYUI_BASE_URL or "").rstrip("/")
        if not self.base_url:
            self.base_url = self._resolve_live_url()
        self.token = token or config.COMFYUI_TOKEN
        self.session = requests.Session()
        if urlsplit(self.base_url).hostname in ("localhost", "127.0.0.1", "::1"):
            self.session.trust_env = False
        if self.token:
            self.session.headers["Authorization"] = f"Bearer {self.token}"

    @staticmethod
    def _resolve_live_url():
        """通过 AutoDL 实例 API 动态取当前 ComfyUI(6006) 地址。"""
        import autodl_control as ac
        c = ac.AutoDLClient()
        uuid_ = c.resolve_instance_uuid()
        return c.get_comfyui_url(uuid_)

    # ---------- 底层请求 ----------
    def _read(self, route, *, timeout, params=None):
        """Retry only idempotent reads on a brief outage, never POST /prompt."""
        for delay in (1, 3, None):
            try:
                response = self.session.get(self.base_url + route, params=params, timeout=timeout,
                                            allow_redirects=False)
            except (requests.Timeout, requests.ConnectionError, requests.exceptions.ChunkedEncodingError):
                if delay is None:
                    raise
            else:
                if response.status_code not in (408, 429, 500, 502, 503, 504) or delay is None:
                    return response
            time.sleep(delay)

    def resolve_aspect(self, ratio):
        if profiles.selected() != "h3":
            return ratio
        node = "ZealmanH3PickReferenceMedia"
        r = self._read(f"/object_info/{node}", timeout=20)
        r.raise_for_status()
        fields = r.json()[node]["input"]
        # Read from the same live node as the aspect choices. An advertised
        # maximum is not a guarantee of available VRAM, so keep the local cap.
        seconds = fields.get("required", {}).get("seconds") or fields.get("optional", {}).get("seconds")
        self._seconds_spec = (seconds[1] if isinstance(seconds, list) and len(seconds) >= 2
                              and isinstance(seconds[1], dict) else {})
        for group in ("required", "optional"):
            spec = fields.get(group, {}).get("aspect_ratio")
            if not spec:
                continue
            choices = spec[0] if isinstance(spec[0], list) else (
                spec[1].get("options", []) if len(spec) > 1 else [])
            for option in choices:
                if isinstance(option, str) and re.search(
                        rf"(?<![\d:]){re.escape(ratio)}(?![\d:])", option.replace(" ", "")):
                    return option
        raise ValueError(f"H3 节点未公布 {ratio} 画幅，已停止提交，请检查节点选项")

    def validate_lengths(self, values):
        """Check every planned clip before spending time rendering the first."""
        spec = getattr(self, "_seconds_spec", {})
        minimum = spec.get("min", 1)
        maximum = spec.get("max", config.TOTAL_DURATION_MAX)
        if not all(isinstance(n, (int, float)) for n in (minimum, maximum)):
            raise ValueError("H3 节点返回的时长限制无效，未提交视频")
        for seconds in values:
            if not minimum <= seconds <= maximum:
                raise ValueError(f"所选 {seconds} 秒超出视频服务支持的 {minimum:g}–{maximum:g} 秒范围，未提交视频")

    def queue_idle(self):
        r = self.session.get(f"{self.base_url}/queue", timeout=10)
        r.raise_for_status()
        q = r.json()
        return q.get("queue_running") == [] and q.get("queue_pending") == []

    def _post_prompt(self, workflow: dict, client_id=None) -> str:
        payload = {"prompt": workflow, "client_id": client_id or str(uuid.uuid4())}
        try:
            r = self.session.post(f"{self.base_url}/prompt", json=payload, timeout=60,
                                  allow_redirects=False)
            if r.status_code in (400, 401, 403, 422):
                try:
                    error = r.json()
                    failures = error.get("node_errors") or {}
                    nodes = ", ".join(str(n.get("class_type") or i) for i, n in failures.items())
                except (ValueError, AttributeError):
                    nodes = ""
                raise GenerationFailed(f"工作流被拒绝（HTTP {r.status_code}），请检查 {nodes[:160] or '节点参数和权限'}")
            r.raise_for_status()
            pid = r.json()["prompt_id"]
            if not isinstance(pid, str) or not re.fullmatch(r"[\w-]+", pid):
                raise ValueError("无效任务号")
            return pid
        except (requests.RequestException, ValueError, TypeError, KeyError) as exc:
            raise SubmissionUnknown(f"提交结果未知，请先核对 ComfyUI 队列和历史。客户端编号 {payload['client_id']}") from exc

    def find_submission(self, client_id):
        """Match a previously sent client id in queue/history, without posting a prompt."""
        def matches(row):
            return (isinstance(row, list) and len(row) >= 4 and isinstance(row[3], dict)
                    and row[3].get("client_id") == client_id)
        found = set()
        r = self._read("/queue", timeout=15)
        r.raise_for_status()
        queue = r.json()
        for key in ("queue_running", "queue_pending"):
            found.update(row[1] for row in queue.get(key, []) if matches(row))
        if not found:
            r = self._read("/history", params={"max_items": 32}, timeout=30)
            r.raise_for_status()
            for pid, row in r.json().items():
                if matches(row.get("prompt")):
                    found.add(pid)
        if len(found) != 1 or not all(isinstance(pid, str) and re.fullmatch(r"[\w-]+", pid) for pid in found):
            raise SubmissionUnknown("没有找到唯一匹配的远端记录，未重新提交，请稍后重新核对")
        return found.pop()

    def _get_history(self, prompt_id: str) -> dict:
        url = f"{self.base_url}/history/{prompt_id}"
        r = self.session.get(url, timeout=30)
        r.raise_for_status()
        return r.json().get(prompt_id, {})

    def _download(self, filename, subfolder, output_type, save_path) -> str:
        params = {"filename": filename, "subfolder": subfolder, "type": output_type}
        r = self._read("/view", params=params, timeout=(10, 90))
        r.raise_for_status()
        if not r.content or "text/" in r.headers.get("Content-Type", "") or b"ftyp" not in r.content[:64]:
            raise ValueError("下载结果不是有效的 MP4 文件头，请重新取回")
        tmp = str(save_path) + ".part"
        with open(tmp, "wb") as f:
            f.write(r.content)
        publish(tmp, save_path)
        return save_path

    def generate_one(self, workflow, save_path, poll_interval=None, timeout=None):
        pid = self._post_prompt(workflow)
        print(f"已提交 prompt_id={pid}。中断后用 resume_one 取回。")
        return self.resume_one(pid, save_path, poll_interval, timeout)

    def resume_one(self, prompt_id, save_path, poll_interval=None, timeout=None):
        history = self._poll(prompt_id, poll_interval or config.POLL_INTERVAL_SEC,
                             timeout if timeout is not None else config.POLL_TIMEOUT_SEC)
        return self._download(*self._extract_output(history), save_path)

    def _poll(self, prompt_id, interval, timeout):
        deadline = time.monotonic() + timeout
        failures = 0
        while time.monotonic() < deadline:
            try:
                history = self._get_history(prompt_id)
                failures = 0
            except (requests.RequestException, ValueError):
                failures += 1
                if failures >= 5:
                    raise
                time.sleep(min(interval * failures, 15))
                continue
            status = history.get("status", {})
            if status.get("status_str") == "error":
                for event, detail in reversed(status.get("messages", [])):
                    if event == "execution_error":
                        raise GenerationFailed(f"{detail.get('node_type')} 运行失败，"
                                               f"{str(detail.get('exception_message'))[:180]}")
                raise GenerationFailed(f"ComfyUI 任务 {prompt_id} 运行失败")
            if status.get("completed"):
                return history
            time.sleep(min(interval, max(0, deadline - time.monotonic())))
        raise TimeoutError(f"等待超时，保留原任务 {prompt_id}")

    @staticmethod
    def _extract_output(history: dict):
        """Prefer the saved MP4 over previews, GIFs, and audio or latent side outputs."""
        candidates = []
        for node in history.get("outputs", {}).values():
            if not isinstance(node, dict):
                continue
            for key in ("videos", "gifs", "images"):
                for item in node.get(key) or []:
                    if not isinstance(item, dict):
                        continue
                    filename = item.get("filename")
                    if isinstance(filename, str) and filename.lower().endswith(".mp4"):
                        candidates.append((filename, item.get("subfolder", ""), item.get("type", "output")))
        if not candidates:
            raise RuntimeError("未找到 MP4 视频输出，请检查视频节点的封装格式")
        return next((item for item in candidates if item[2] == "output"), candidates[0])


def load_workflow_template(path=None) -> dict:
    """加载真实抓取的 Zealman 工作流模板（API 格式）。"""
    with open(path or profiles.template_path(), encoding="utf-8-sig") as f:
        wf = json.load(f)
    if not isinstance(wf, dict) or not wf or any(
            not isinstance(n, dict) or not isinstance(n.get("inputs"), dict) or
            not n.get("class_type") for n in wf.values()):
        raise ValueError("需要 ComfyUI 的 API 格式 JSON，请勿选择画布导出文件")
    return wf


def generate_batch(workflow_template: dict, prompt_batch: list,
                   client: ComfyUIClient = None, concurrency=1):
    """批量生成：把 prompt_batch 里每条提示词注入 workflow 模板，逐个/并发生成。

    workflow_template: 从 ComfyUI 导出的工作流 JSON（dict）
    prompt_batch: module2 产出的提示词批次
    concurrency: 并发数（取决于 AutoDL 显存，默认 1）
    """
    client = client or ComfyUIClient()
    results = []

    # 阶段 A 先串行跑通，后续阶段再升级并发
    batch_id = uuid.uuid4().hex
    for i, item in enumerate(prompt_batch, 1):
        wf = inject_prompt(workflow_template, item)
        save_path = f"{config.OUTPUTS_DIR}/{batch_id}_seg{i:02d}.mp4"
        path = client.generate_one(wf, save_path)
        results.append({"shot_id": item["shot_id"], "path": path})
        print(f"[镜头 {item['shot_id']}] 完成 -> {path}")

    return results


def media_inputs(workflow):
    matches = [n["inputs"] for n in workflow.values()
               if n.get("class_type") == "ZealmanH3PickReferenceMedia"]
    if len(matches) != 1:
        raise ValueError("模板需要且只能有一个 ZealmanH3PickReferenceMedia 节点")
    return matches[0]


def inject_prompt(workflow, item):
    """默认直接输出原片。保留源模板，旧版 RTX 分支仅供显式调试。"""
    wf = copy.deepcopy(workflow)
    if profiles.selected() == "wan22":
        return profiles.wan(wf, item)
    profile = _bindings()
    if profile:
        return _inject_custom(wf, item, profile)
    if not item.get("use_rtx", False):
        for key, node in list(wf.items()):
            if node.get("class_type") != "RTXVideoSuperResolution":
                continue
            source = node["inputs"]["images"]
            for downstream in wf.values():
                inputs = downstream.get("inputs", {})
                for field, link in inputs.items():
                    if link == [key, 0]:
                        inputs[field] = source
            del wf[key]
    inputs = media_inputs(wf)
    inputs["prompt"] = item["prompt"]
    inputs["seconds"] = int(item["duration_sec"])
    if item.get("aspect_ratio"):
        inputs["aspect_ratio"] = item["aspect_ratio"]
    for k in inputs:
        if k.startswith(("ref_image_", "ref_audio_", "ref_video_")):
            inputs[k] = ""
    if item.get("quality"):
        inputs["megapixels"] = {"draft": 0.41, "standard": 0.59, "high": 0.98}[item["quality"]]
    if "seed" in item:
        for node in wf.values():
            if node.get("class_type") == "easy seed":
                node["inputs"]["seed"] = int(item["seed"])
    inputs["media_files"] = "[]"
    return inject_ref_images(wf, item)


def inject_ref_images(workflow, item, client=None):
    wf = copy.deepcopy(workflow)
    refs = item.get("ref_images") or []
    if len(refs) > config.REF_IMAGE_MAX or any(not name for name in refs):
        raise ValueError("参考图过多或上传结果为空")
    inputs = media_inputs(wf)
    for i in range(config.REF_IMAGE_MAX):
        inputs[f"ref_image_{i}"] = refs[i] if i < len(refs) else ""
    source = next(k for k, v in wf.items() if v.get("class_type") == "ZealmanH3PickReferenceMedia")
    for node in wf.values():
        if node.get("class_type") == "MiniMaxH3ReferenceToVideo":
            target = node["inputs"]
            for key in list(target):
                if key.startswith("ref_images.ref_image_"):
                    del target[key]
            for i in range(len(refs)):
                target[f"ref_images.ref_image_{i}"] = [source, i]
    return wf


def upload_image_to_server(client, local_path):
    name = f"ts_{uuid.uuid4().hex}{Path(local_path).suffix.lower()}"
    mime = mimetypes.guess_type(name)[0] or "application/octet-stream"
    with open(local_path, "rb") as f:
        r = client.session.post(f"{client.base_url}/upload/image",
                                files={"image": (name, f, mime)}, timeout=120)
    r.raise_for_status()
    result = r.json()
    if not result.get("name"):
        raise RuntimeError(f"未收到参考图 {name} 的文件名")
    return "/".join(filter(None, [result.get("subfolder"), result["name"]]))


def _bindings():
    path = os.getenv("TSSL_WORKFLOW_BINDINGS", "").strip()
    if not path:
        return None
    bindings = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    if not isinstance(bindings, dict) or not bindings.get("prompt"):
        raise ValueError("工作流映射缺少 prompt")
    images = bindings.get("images", [])
    if not isinstance(images, list) or len(images) > config.REF_IMAGE_MAX:
        raise ValueError("自定义模板的 images 应为不超过 9 项的列表")
    if not 0 <= int(bindings.get("min_images", len(images))) <= len(images):
        raise ValueError("请检查自定义模板的 min_images")
    return bindings


def profile_name():
    if profiles.selected() == "wan22":
        return "Wan 2.2 · 5B 首帧 / 文生视频"
    binding = _bindings()
    return str(binding.get("name") or "自定义 ComfyUI") if binding else "H3 · 参考生视频"


def image_limit():
    if profiles.selected() == "wan22":
        return 1
    binding = _bindings()
    return min(config.REF_IMAGE_MAX, len(binding.get("images", []))) if binding else config.REF_IMAGE_MAX


def frame_available(num_images):
    if profiles.selected() == "wan22":
        return True
    binding = _bindings()
    return (not binding or bool(binding.get("allow_tail_frame"))) and num_images < image_limit()


def validate_template(wf, num_images, continuity):
    """Reject missing targets before starting a paid instance."""
    if profiles.selected() == "wan22":
        if num_images > 1 or not {"1","2","3","5","7","8","9","12"}.issubset(wf):
            raise ValueError("请检查内置 Wan 2.2 模板和起始帧")
        return
    binding = _bindings()
    if not binding:
        media_inputs(wf)
        if num_images and not any(n.get("class_type") == "MiniMaxH3ReferenceToVideo" for n in wf.values()):
            raise ValueError("模板缺少 H3 参考生视频节点")
        return
    if not (binding.get("seconds") or binding.get("frames")):
        raise ValueError("工作流映射需要 seconds 或 frames")
    if not (binding.get("aspect_ratio") or (binding.get("height") and binding.get("width"))):
        raise ValueError("工作流映射需要宽高或画幅参数")
    if continuity and not binding.get("allow_tail_frame"):
        raise ValueError("此自定义模板未声明支持尾帧衔接，请选择独立镜头")
    # A fixed image loader must never silently use a template image when a slot is missing.
    if num_images < int(binding.get("min_images", len(binding.get("images", [])))):
        raise ValueError("自定义模板有必需的图片输入，请补齐参考图")
    _inject_custom(copy.deepcopy(wf), {"prompt":"check", "duration_sec":5, "seed":1,
        "aspect_ratio":"9:16", "ref_images":["check.png"]*(num_images + int(continuity))}, binding)


def _inject_custom(wf, item, binding):
    """Map scalar fields in a trusted ComfyUI API JSON. Node IDs are strings."""
    seen = set()

    def set_field(slot, value):
        if not isinstance(slot, list) or len(slot) != 2:
            raise ValueError("映射项需要 [节点号, 输入名]")
        node, key = slot
        try:
            data = wf[str(node)]["inputs"]
            if key not in data:
                raise KeyError(key)
        except (KeyError, TypeError) as e:
            raise ValueError(f"找不到工作流输入 {node}/{key}") from e
        coordinate = (str(node), key)
        if coordinate in seen:
            raise ValueError(f"多个参数不能共享同一个工作流输入 {node}/{key}")
        if isinstance(data[key], (list, dict)):
            raise ValueError(f"{node}/{key} 已连接其他节点，请映射到上游的标量输入")
        seen.add(coordinate)
        data[key] = value

    aspect = item.get("aspect_ratio", "9:16")
    quality = item.get("quality", "standard")
    short, long = {"draft": (480, 864), "standard": (576, 1024), "high": (768, 1344)}[quality]
    w, h = {"9:16": (short, long), "16:9": (long, short), "1:1": (short, short)}[aspect]
    fps = int(binding.get("fps", 24))
    seconds = int(item["duration_sec"])
    stride = max(1, int(binding.get("stride", 1)))
    base = int(binding.get("offset", 0))
    frames = max(1, round((seconds * fps - base)/stride))*stride + base
    values = {"prompt":item["prompt"], "width":w, "height":h, "seconds":seconds,
              "frames":frames, "seed":item.get("seed"), "aspect_ratio":binding.get("ratios", {}).get(aspect, aspect)}
    for field, value in values.items():
        if binding.get(field) and value is not None:
            set_field(binding[field], value)
    refs, slots = item.get("ref_images") or [], binding.get("images", [])
    if len(refs) > len(slots):
        raise ValueError("自定义工作流没有足够的参考图插槽")
    for i, slot in enumerate(slots):
        set_field(slot, refs[i] if i < len(refs) else "")
    return wf

# Motion Context is optional. Keep the portable single-frame profile independent of these nodes.
_MOTION = "MiniMaxH3MotionContext"
_MOTION_INPUTS = {
    "": ("conditioning", "latent", "context_latent", "context_length", "audio_context_length",
         "vae", "audio_vae", "hold", "geiru_drop", "sound_release"),
    "LoadLatent": ("latent_path", "clip_index", "stock_format", "folder"),
    "SaveLatent": ("latent", "filename_prefix", "clip_index"),
    "Trim": ("images", "audio", "trim_frames", "fps", "level_first_frame", "match_tail", "geiru_drop"),
}


def supports_motion(client):
    """Use node schemas from the actual server. Never submit a test prompt to discover support."""
    if profiles.selected() != "h3":
        return False
    for suffix, inputs in _MOTION_INPUTS.items():
        name = _MOTION + suffix
        response = client._read(f"/object_info/{name}", timeout=15)
        if response.status_code == 404:
            return False
        response.raise_for_status()
        groups = response.json().get(name, {}).get("input", {})
        if not all(any(field in groups.get(group, {}) for group in ("required", "optional"))
                   for field in inputs):
            return False
    return True


def with_motion(wf, job_id, index, *, load, save):
    """Wire an isolated H3 chain. Index is zero-based. Only previous clips have saved latents."""
    if not load and not save:
        return wf
    if profiles.selected() != "h3" or not re.fullmatch(r"[0-9a-f]{32}", job_id) or index < int(load):
        raise ValueError("运动衔接只适用于内置 H3 工作流及有效任务编号")

    def find(name):
        ids = [k for k, n in wf.items() if n.get("class_type") == name]
        if len(ids) != 1:
            raise ValueError(f"运动衔接需要一个 {name} 节点")
        return ids[0], wf[ids[0]]["inputs"]

    def add(kind, **inputs):
        key = str(max((int(k) for k in wf if k.isdecimal()), default=0) + 1)
        wf[key] = {"class_type": _MOTION + kind, "inputs": inputs}
        return key

    chain = "h3_context/tssl_" + job_id
    sampler_id, sampler = find("SamplerCustomAdvanced")
    extras = {}
    if load:
        source, ref = find("MiniMaxH3ReferenceToVideo")
        _, output = find("ZealmanVideoOutput")
        _, guide = find("BasicGuider")
        if (guide.get("conditioning") != [source, 0] or sampler.get("latent_image") != [source, 1]
                or output.get("frame_rate") != 24 or "audio" not in output):
            raise ValueError("模板的采样、音轨或帧率与 H3 运动衔接不兼容")
        previous = add("LoadLatent", latent_path=chain, clip_index=index,
                       folder="output", stock_format=False)
        length = 22
        # Set the native H3 frame count (17n+5) nearest to the desired duration after trimming.
        requested = int(media_inputs(wf)["seconds"]) * 24 + length
        ref["length"] = 5 + 17 * round((requested - 5) / 17)
        ctx = add("", context_latent=[previous, 0], conditioning=[source, 0],
                  latent=[source, 1], vae=ref["vae"], audio_vae=ref["audio_vae"],
                  hold="pinned", context_length=str(length), audio_context_length=18,
                  geiru_drop=False, sound_release=12)
        guide["conditioning"] = [ctx, 0]
        sampler["latent_image"] = [ctx, 2]
        trim = add("Trim", images=output["images"], audio=output["audio"],
                   trim_frames=[ctx, 1], fps=24.0, level_first_frame=True,
                   match_tail=True, geiru_drop=[ctx, 3])
        output.update(images=[trim, 0], audio=[trim, 1])
        extras = {"pin_frames": [ctx, 1], "geiru_drop": [ctx, 3]}
    if save:
        add("SaveLatent", latent=[sampler_id, 0], filename_prefix=chain + "/clip",
            clip_index=index + 1, **extras)
    return wf
