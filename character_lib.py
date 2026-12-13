# -*- coding: utf-8 -*-
"""角色仓库 — 本地文件夹存储的角色管理模块

存储结构（每个角色一个子文件夹）：
  E:\天素罗\视频流水线\角色仓库\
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
import time

import config


def _safe_name(name: str) -> str:
    """角色名 -> 安全文件夹名（去掉路径非法字符）。"""
    for ch in '\\/:*?"<>|':
        name = name.replace(ch, "_")
    return name.strip() or "未命名角色"


def list_characters() -> list:
    """列出所有角色，返回 [{name, description, images: [文件名], image_count}]。"""
    if not os.path.isdir(config.CHARACTER_LIB_DIR):
        return []
    result = []
    for folder in sorted(os.listdir(config.CHARACTER_LIB_DIR)):
        full = os.path.join(config.CHARACTER_LIB_DIR, folder)
        if not os.path.isdir(full):
            continue
        info = {}
        info_path = os.path.join(full, "info.json")
        if os.path.exists(info_path):
            try:
                with open(info_path, encoding="utf-8") as f:
                    info = json.load(f)
            except Exception:
                info = {}
        images = _list_images(full)
        result.append({
            "name": info.get("name", folder),
            "folder": folder,
            "description": info.get("description", ""),
            "images": images,
            "image_count": len(images),
        })
    return result


def _list_images(folder: str) -> list:
    exts = (".png", ".jpg", ".jpeg", ".webp", ".bmp")
    return sorted([f for f in os.listdir(folder)
                   if f.lower().endswith(exts) and f.lower() != "info.json"])


def create_character(name: str, description: str = "") -> dict:
    """新建角色（空文件夹 + info.json）。返回角色信息。"""
    name = name.strip()
    if not name:
        raise ValueError("角色名不能为空")
    folder = _safe_name(name)
    full = os.path.join(config.CHARACTER_LIB_DIR, folder)
    if os.path.exists(full):
        raise ValueError(f"角色「{name}」已存在")
    os.makedirs(full, exist_ok=True)
    _write_info(full, name, description)
    return {"name": name, "folder": folder, "description": description,
            "images": [], "image_count": 0}


def _write_info(folder: str, name: str, description: str):
    with open(os.path.join(folder, "info.json"), "w", encoding="utf-8") as f:
        json.dump({"name": name, "description": description}, f, ensure_ascii=False, indent=2)


def update_character(folder: str, name: str = None, description: str = None) -> dict:
    """更新角色名/描述。folder 是子文件夹名（稳定标识）。"""
    full = os.path.join(config.CHARACTER_LIB_DIR, folder)
    if not os.path.isdir(full):
        raise ValueError("角色不存在")
    info_path = os.path.join(full, "info.json")
    info = {}
    if os.path.exists(info_path):
        try:
            with open(info_path, encoding="utf-8") as f:
                info = json.load(f)
        except Exception:
            info = {}
    new_name = (name or info.get("name", folder)).strip()
    new_desc = description if description is not None else info.get("description", "")
    _write_info(full, new_name, new_desc)
    return {"name": new_name, "folder": folder, "description": new_desc}


def delete_character(folder: str):
    """删除角色（整个子文件夹）。"""
    full = os.path.join(config.CHARACTER_LIB_DIR, folder)
    if not os.path.isdir(full):
        raise ValueError("角色不存在")
    shutil.rmtree(full)


def add_image(folder: str, filename: str) -> str:
    """记录角色新增了一张图（实际文件由上传接口写入，这里只做登记校验）。"""
    full = os.path.join(config.CHARACTER_LIB_DIR, folder)
    if not os.path.isdir(full):
        raise ValueError("角色不存在")
    return filename


def remove_image(folder: str, filename: str):
    """删除角色里的某张图。"""
    full = os.path.join(config.CHARACTER_LIB_DIR, folder)
    path = os.path.join(full, filename)
    if os.path.exists(path):
        os.remove(path)


def get_image_path(folder: str, filename: str) -> str:
    """返回角色图片的绝对路径（供预览）。"""
    full = os.path.join(config.CHARACTER_LIB_DIR, folder, filename)
    if not os.path.exists(full):
        raise ValueError("图片不存在")
    return full


if __name__ == "__main__":
    config.ensure_dirs()
    print("角色列表:", list_characters())
