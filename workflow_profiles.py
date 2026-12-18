"""Portable ComfyUI profiles. No credentials or instance lifecycle code in this module."""

import hashlib
import json
import os
import re
from pathlib import Path

import config


def selected():
    profile = os.getenv("TSSL_WORKFLOW", "").strip().lower() or (
        "custom" if os.getenv("TSSL_WORKFLOW_BINDINGS") else "h3")
    if profile not in ("h3", "wan22", "custom"):
        raise ValueError("TSSL_WORKFLOW 支持 h3、wan22 或 custom")
    if profile == "custom":
        if not os.getenv("TSSL_WORKFLOW_PATH") or not os.getenv("TSSL_WORKFLOW_BINDINGS"):
            raise ValueError("自定义工作流须同时设置模板和字段映射")
    elif os.getenv("TSSL_WORKFLOW_BINDINGS"):
        raise ValueError("自定义字段映射需要 TSSL_WORKFLOW=custom")
    return profile


def template_path():
    if selected() == "wan22":
        if os.getenv("TSSL_WORKFLOW_PATH"):
            raise ValueError("wan22 使用内置模板，请移除 TSSL_WORKFLOW_PATH")
        return Path(config.WORKFLOW_DIR) / "wan22_5b_api.json"
    return os.getenv("TSSL_WORKFLOW_PATH") or Path(config.WORKFLOW_DIR) / "captured_workflow_api.json"


def signature(template, bindings):
    body = json.dumps([selected(), template, bindings], sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(body.encode()).hexdigest()


def _wan_text(script):
    # The text encoder has no H3 subject slots. Retain the names, role descriptions and scene.
    if not script.strip().lower().startswith("subject_definitions:"):
        return script
    sections = re.split(r"(?mi)^\s*(subject_definitions|detailed_description|summary|"
                        r"retention_analysis|overall_soundscape|non_diegetic_music):\s*", script)
    values = {k.lower(): v.strip() for k, v in zip(sections[1::2], sections[2::2])}
    scene = values.get("detailed_description") or values.get("summary", "")
    if not scene:
        raise ValueError("请为 Wan 补充画面描述")
    subjects = values["subject_definitions"]
    cast = {n: name.strip() for n, name in re.findall(
        r"<Subject (\d+)> is (.*?)(?: in <Picture \d+>)?\.", subjects)}
    subjects = re.sub(r"<Subject \d+> is | in <Picture \d+>", "", subjects)
    scene = re.sub(r"<Subject (\d+)>", lambda m: cast.get(m[1], "主体"), scene)
    scene = re.sub(r"\[Shot \d+\]\s*", "", scene)
    return subjects + "\n" + scene


WAN_MODELS = {
    "1": ("unet_name", "TSSL_WAN_UNET"),
    "2": ("clip_name", "TSSL_WAN_CLIP"),
    "3": ("vae_name", "TSSL_WAN_VAE"),
}


def resolve_wan_models(wf, client):
    """Resolve installed subdirectories from node metadata. Never fetch model files."""
    resolved = {}
    for key, (field, variable) in WAN_MODELS.items():
        node = wf[key]
        expected = os.getenv(variable) or node["inputs"][field]
        kind = node["class_type"]
        r = client.session.get(f"{client.base_url}/object_info/{kind}", timeout=20)
        r.raise_for_status()
        info = r.json().get(kind, {}).get("input", {}).get("required", {}).get(field, [])
        if not info:
            raise ValueError(f"服务缺少 {kind} 输入，请检查 ComfyUI")
        names = info[0] if isinstance(info[0], list) else info[1].get("options", [])
        found = [name for name in names if str(name).replace("\\", "/").split("/")[-1] == expected]
        if expected in names:
            resolved[key] = expected
        elif len(found) == 1:
            resolved[key] = found[0]
        else:
            raise ValueError(f"未能定位 {expected}，请安装权重或填写 {variable}")
    return resolved


def wan(wf, item):
    refs = item.get("ref_images", [])
    if len(refs) > 1:
        raise ValueError("Wan 2.2 只支持一张起始帧")
    if refs:
        wf["7"]["inputs"]["image"] = refs[0]
    else:
        del wf["7"]
        wf["8"]["inputs"].pop("start_image")
    for k, (field, variable) in WAN_MODELS.items():
        name = item.get("models", {}).get(k) or os.getenv(variable)
        if name:
            wf[k]["inputs"][field] = name
    short, long = {"draft": (480, 864), "standard": (576, 1024),
                   "high": (704, 1280)}[item.get("quality", "standard")]
    width, height = {"9:16": (short, long), "16:9": (long, short),
                     "1:1": (short, short)}[item.get("aspect_ratio", "9:16")]
    wf["8"]["inputs"].update(width=width, height=height, length=int(item["duration_sec"])*24 + 1)
    wf["5"]["inputs"]["text"] = _wan_text(item["prompt"])
    wf["9"]["inputs"]["seed"] = int(item.get("seed", 1))
    return wf
