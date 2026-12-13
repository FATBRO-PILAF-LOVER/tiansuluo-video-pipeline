# -*- coding: utf-8 -*-
"""模块 3：批量视频生成 — 对接 AutoDL 上的 ComfyUI（MiniMax H3）

ComfyUI 对外提供标准 HTTP API：
- POST /prompt          提交工作流，返回 {"prompt_id": "..."}
- GET  /history/{id}    查询任务状态，成功后含输出文件
- GET  /view            下载生成的文件

流程：构造 workflow → 提交 → 轮询 → 失败重试 → 下载。
"""

import json
import time
import uuid
import requests

import config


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
    def _post_prompt(self, workflow: dict) -> str:
        url = f"{self.base_url}/prompt"
        payload = {"prompt": workflow, "client_id": str(uuid.uuid4())}
        r = self.session.post(url, json=payload, timeout=60)
        r.raise_for_status()
        return r.json()["prompt_id"]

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
        with open(save_path, "wb") as f:
            f.write(r.content)
        return save_path

    # ---------- 高层接口 ----------
    def generate_one(self, workflow: dict, save_path: str,
                     poll_interval=None, timeout=None) -> str:
        """提交一个生成任务，轮询直到成功，下载到 save_path，返回路径。

        失败自动重试（最多 MAX_RETRY 次，指数退避）。
        """
        poll_interval = poll_interval or config.POLL_INTERVAL_SEC
        timeout = timeout or config.POLL_TIMEOUT_SEC

        last_err = None
        for attempt in range(config.MAX_RETRY + 1):
            try:
                prompt_id = self._post_prompt(workflow)
                output = self._poll(prompt_id, poll_interval, timeout)
                # 提取第一个视频文件
                fn, sub, otype = self._extract_output(output)
                return self._download(fn, sub, otype, save_path)
            except Exception as e:
                last_err = e
                if attempt < config.MAX_RETRY:
                    backoff = config.RETRY_BACKOFF[min(attempt, len(config.RETRY_BACKOFF) - 1)]
                    time.sleep(backoff)
        raise RuntimeError(f"生成失败（已重试 {config.MAX_RETRY} 次）: {last_err}")

    def _poll(self, prompt_id, interval, timeout):
        """轮询任务直到成功，返回 history 里的输出节点结果。"""
        start = time.time()
        while time.time() - start < timeout:
            history = self._get_history(prompt_id)
            if history:
                status = history.get("status", {})
                if status.get("completed"):
                    return history
                if status.get("status_str") == "error":
                    raise RuntimeError("ComfyUI 任务报错: " + json.dumps(status, ensure_ascii=False))
            time.sleep(interval)
        raise TimeoutError(f"任务超时（>{timeout}s）")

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
        wf = inject_ref_images(wf, item)   # 注入多图参考
        save_path = f"{config.OUTPUTS_DIR}/shot_{item['shot_id']:02d}.mp4"
        path = client.generate_one(wf, save_path)
        results.append({"shot_id": item["shot_id"], "path": path})
        print(f"[镜头 {item['shot_id']}] 完成 -> {path}")

    return results


def inject_prompt(workflow: dict, item: dict) -> dict:
    """把提示词/时长注入 Zealman 工作流的 ZealmanH3PickReferenceMedia 节点。

    真实结构（从 history 抓取确认）：
    - 节点 class_type = "ZealmanH3PickReferenceMedia"
    - inputs.prompt   = 结构化提示词全文
    - inputs.seconds  = 单段时长（秒）
    """
    import copy
    wf = copy.deepcopy(workflow)

    for node in wf.values():
        if node.get("class_type") == "ZealmanH3PickReferenceMedia":
            node["inputs"]["prompt"] = item["prompt"]
            if item.get("duration_sec"):
                node["inputs"]["seconds"] = int(item["duration_sec"])
    return wf


def inject_ref_images(workflow: dict, item: dict, client=None) -> dict:
    """把多张参考图注入 ZealmanH3PickReferenceMedia 的 ref_image_0..8 槽位。

    原生支持最多 9 张参考图 + 3 参考视频 + 3 参考音频。
    item["ref_images"] = [文件名列表]（需已通过 client.upload_image 上传到服务器）
    """
    import copy
    wf = copy.deepcopy(workflow)

    refs = item.get("ref_images") or config.CHARACTER_REF_IMAGES
    for node in wf.values():
        if node.get("class_type") == "ZealmanH3PickReferenceMedia":
            inputs = node["inputs"]
            # 先清空所有图槽
            for k in list(inputs.keys()):
                if k.startswith("ref_image_"):
                    inputs[k] = ""
            # 依次填入
            for i, fn in enumerate(refs[:9]):
                inputs[f"ref_image_{i}"] = fn
    return wf


# ---------- 参考图上传 ----------
def upload_image_to_server(client: ComfyUIClient, local_path: str) -> str:
    """把本地参考图上传到 ComfyUI 服务器，返回服务器端文件名。

    参考图必须先上传，才能在 ref_image_N 槽位中引用。
    """
    import os
    url = f"{client.base_url}/upload/image"
    with open(local_path, "rb") as f:
        r = client.session.post(
            url,
            files={"image": (os.path.basename(local_path), f, "image/png")},
            data={"overwrite": "true"},
            timeout=120,
        )
    r.raise_for_status()
    return r.json().get("name", os.path.basename(local_path))


if __name__ == "__main__":
    print("模块3：需要先提供 ComfyUI workflow 模板 JSON 才能联调。")
    print("请先在 ComfyUI 界面跑通一次，导出 workflow JSON 放入 workflow/ 目录。")
