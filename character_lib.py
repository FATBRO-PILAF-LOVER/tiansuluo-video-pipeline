# -*- coding: utf-8 -*-
"""角色仓库 — 本地文件夹存储的角色管理模块

存储结构（每个角色一个子文件夹）：
  角色仓库/
  ├── 天素罗\
  │   ├── 图1.png
  │   ├── 图2.png
  │   └── info.json          # {名称, 描述}
  └── 角色二\
      ├── ...

增删改查全部落到本地文件，用户可直接在文件夹里手动增删图片/改描述，
前端自动扫描展示。
"""

import os
import json
import shutil
from pathlib import Path
import uuid

import config


def _safe_name(name: str) -> str:
    """角色名 -> 安全文件夹名（去掉路径非法字符）。"""
    for ch in '\\/:*?"<>|':
        name = name.replace(ch, "_")
    return name.strip() or "未命名角色"


IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}


def _reserved(folder):
    if hasattr(os.path, "isreserved"):
        return os.path.isreserved(folder)
    return os.name == "nt" and Path(folder).is_reserved()


def folder_path(folder, *, exists=True):
    root = Path(config.CHARACTER_LIB_DIR).resolve()
    if (not folder or folder != _safe_name(folder) or folder.strip(" .") != folder
            or "\x00" in folder or Path(folder).name != folder or _reserved(folder)):
        raise ValueError("角色文件夹名称无效")
    path = root / folder
    if path.is_symlink() or path.resolve().parent != root or path.resolve().name != folder:
        raise ValueError("角色文件夹超出仓库范围")
    if exists and not path.is_dir():
        raise ValueError("角色不存在")
    return path


def get_character(folder):
    path = folder_path(folder)
    info_path = path/"info.json"
    if info_path.is_symlink():
        raise ValueError("角色描述文件无效")
    info = {}
    if info_path.is_file():
        try:
            info = json.loads(info_path.read_text(encoding="utf-8-sig"))
            if not isinstance(info, dict) or not all(
                isinstance(info.get(k, ""), str) for k in ("name", "description")
            ):
                raise ValueError
        except ValueError as exc:
            raise ValueError(f"请检查仓库 {folder} 的 info.json") from exc
    images = sorted(p.name for p in path.iterdir() if p.suffix.lower() in IMAGE_EXTS
                    and p.is_file() and not p.is_symlink())
    return {"name": info.get("name") or folder, "description": info.get("description", ""),
            "folder": folder, "images": images, "image_count": len(images)}


def list_characters():
    root = Path(config.CHARACTER_LIB_DIR)
    if not root.is_dir():
        return []
    characters = []
    for p in sorted(root.iterdir()):
        if p.is_dir() and not p.is_symlink():
            try:
                characters.append(get_character(p.name))
            except ValueError:
                continue
    return characters


def create_character(name: str, description: str = "") -> dict:
    """新建角色（空文件夹 + info.json）。返回角色信息。"""
    name = name.strip()
    if not name:
        raise ValueError("角色名不能为空")
    folder = _safe_name(name)
    full = folder_path(folder, exists=False)
    if os.path.exists(full):
        raise ValueError(f"角色「{name}」已存在")
    os.makedirs(full, exist_ok=False)
    _write_info(full, name, description)
    return {"name": name, "folder": folder, "description": description,
            "images": [], "image_count": 0}


def _write_info(folder, name, description):
    path = Path(folder)
    new = path / f"info-{uuid.uuid4().hex}.tmp"
    new.write_text(json.dumps({"name": name, "description": description},
                               ensure_ascii=False, indent=2), encoding="utf8")
    new.replace(path / "info.json")


def update_character(folder: str, name: str = None, description: str = None) -> dict:
    before = get_character(folder)
    new_name = (name if name is not None else before["name"]).strip()
    new_desc = description if description is not None else before["description"]
    if not new_name:
        raise ValueError("角色名不能为空")
    _write_info(folder_path(folder), new_name, new_desc)
    return get_character(folder)


def delete_character(folder: str):
    """删除角色（整个子文件夹）。"""
    shutil.rmtree(folder_path(folder))


def remove_image(folder: str, filename: str):
    Path(get_image_path(folder, filename)).unlink()


def get_image_path(folder: str, filename: str) -> str:
    if filename not in get_character(folder)["images"]:
        raise ValueError("图片不存在")
    return str(folder_path(folder) / filename)
