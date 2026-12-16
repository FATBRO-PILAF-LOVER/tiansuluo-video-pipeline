# -*- coding: utf-8 -*-
"""模块 3：批量视频生成 — 对接 AutoDL 上的 ComfyUI（MiniMax H3）

ComfyUI 对外提供标准 HTTP API：
- POST /prompt          提交工作流，返回 {"prompt_id": "..."}
- GET  /history/{id}    查询任务状态，成功后含输出文件
- GET  /view            下载生成的文件

一次提交，按 prompt_id 查询和恢复下载。
"""

import copy
import mimetypes
import os
import re
import json
import time
import uuid
import requests

import config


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
    def resolve_aspect(self, ratio):
        node = "ZealmanH3PickReferenceMedia"
        r = self.session.get(f"{self.base_url}/object_info/{node}", timeout=20)
        r.raise_for_status()
        fields = r.json()[node]["input"]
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

    def queue_idle(self):
        r = self.session.get(f"{self.base_url}/queue", timeout=10)
        r.raise_for_status()
        q = r.json()
        return q.get("queue_running") == [] and q.get("queue_pending") == []

    def _post_prompt(self, workflow: dict) -> str:
        payload = {"prompt": workflow, "client_id": str(uuid.uuid4())}
        try:
            r = self.session.post(f"{self.base_url}/prompt", json=payload, timeout=60,
                                  allow_redirects=False)
            if r.status_code in (400, 401, 403, 422):
                raise GenerationFailed(f"ComfyUI 拒绝此工作流（HTTP {r.status_code}），请检查节点参数和权限")
            r.raise_for_status()
            pid = r.json()["prompt_id"]
            if not isinstance(pid, str) or not re.fullmatch(r"[\w-]+", pid):
                raise ValueError("无效任务号")
            return pid
        except (requests.RequestException, ValueError, TypeError, KeyError) as exc:
            raise SubmissionUnknown(f"提交结果未知，请先核对 ComfyUI 队列和历史。客户端编号 {payload['client_id']}") from exc

    def _get_history(self, prompt_id: str) -> dict:
        url = f"{self.base_url}/history/{prompt_id}"
        r = self.session.get(url, timeout=30)
        r.raise_for_status()
        return r.json().get(prompt_id, {})

    def _download(self, filename, subfolder, output_type, save_path) -> str:
        url = f"{self.base_url}/view"
        params = {"filename": filename, "subfolder": subfolder, "type": output_type}
        r = self.session.get(url, params=params, timeout=300)
        r.raise_for_status()
        if not r.content or "text/" in r.headers.get("Content-Type", "") or b"ftyp" not in r.content[:64]:
            raise ValueError("下载结果不是有效的 MP4 文件头，请重新取回")
        tmp = str(save_path) + ".part"
        with open(tmp, "wb") as f:
            f.write(r.content)
        os.replace(tmp, save_path)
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
        while time.monotonic() < deadline:
            history = self._get_history(prompt_id)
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
        """从 history 里取出输出视频的文件名/子目录/类型。

        Zealman 镜像的视频输出节点（ZealmanVideoOutput）把视频放在
        `images` 键里（metadata.kind == "video"），因此按优先级依次探测：
        videos > gifs > images（且 metadata.kind 为 video，或文件名以 .mp4 结尾）。
        """
        outputs = history.get("outputs", {})
        for node_id, node_out in outputs.items():
            # 优先标准 videos 键
            if "videos" in node_out and node_out["videos"]:
                item = node_out["videos"][0]
                return item["filename"], item.get("subfolder", ""), item.get("type", "output")
            # gifs
            if "gifs" in node_out and node_out["gifs"]:
                item = node_out["gifs"][0]
                return item["filename"], item.get("subfolder", ""), item.get("type", "output")
            # Zealman：视频放在 images 键，metadata.kind == video 或 .mp4 结尾
            if "images" in node_out and node_out["images"]:
                for item in node_out["images"]:
                    meta = item.get("metadata", {})
                    fn = item.get("filename", "")
                    if meta.get("kind") == "video" or fn.lower().endswith((".mp4", ".webm", ".mov")):
                        return fn, item.get("subfolder", ""), item.get("type", "output")
        raise RuntimeError("未在结果中找到视频输出")


def load_workflow_template(path=None) -> dict:
    """加载真实抓取的 Zealman 工作流模板（API 格式）。"""
    path = path or f"{config.WORKFLOW_DIR}/captured_workflow_api.json"
    with open(path, encoding="utf-8") as f:
        return json.load(f)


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
    for item in prompt_batch:
        wf = inject_prompt(workflow_template, item)
        save_path = f"{config.OUTPUTS_DIR}/shot_{item['shot_id']:02d}.mp4"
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
    return wf


def upload_image_to_server(client, local_path):
    name = os.path.basename(local_path)
    mime = mimetypes.guess_type(name)[0] or "application/octet-stream"
    with open(local_path, "rb") as f:
        r = client.session.post(f"{client.base_url}/upload/image",
                                files={"image": (name, f, mime)}, timeout=120)
    r.raise_for_status()
    result = r.json()
    if not result.get("name"):
        raise RuntimeError(f"未收到参考图 {name} 的文件名")
    return "/".join(filter(None, [result.get("subfolder"), result["name"]]))
