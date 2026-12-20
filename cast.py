"""Resolve the exact images and the same immutable character facts for writing and rendering."""
import hashlib
import json
import re
from pathlib import Path

import config
import character_lib

PICTURE = re.compile(r"<Picture\s+(\d+)>", re.I)


def _file(root, name):
    root = Path(root).resolve()
    path = root / name
    if path.resolve().parent != root or not path.is_file() or path.is_symlink():
        raise ValueError(f"找不到参考图 {name}，请重新选择")
    return path


def prepare(refs):
    """An entry may carry a library character without an image. Only real files get indices."""
    entries, paths, folders = [], [], set()
    if len(refs) > config.REF_IMAGE_MAX:
        raise ValueError("最多选择 9 个参考项")
    if sum(r.get("kind") == "env" for r in refs) > config.ENV_IMAGE_MAX:
        raise ValueError("环境图最多两张")
    for ref in refs:
        image, folder = ref.get("image", ""), ref.get("folder", "")
        kind = ref.get("kind", "char")
        if kind not in ("char", "env") or not isinstance(folder, str) or not isinstance(image, str):
            raise ValueError("参考图名称或类型无效")
        if not folder and not image:
            raise ValueError("请选择角色或上传图片")
        entry = {"kind": kind, "folder": folder, "image": image, "picture": None,
                 "name": "", "description": ""}
        if folder:
            if kind != "char" or folder.casefold() in folders:
                raise ValueError("角色仓库每个角色只能选一次，环境请单独上传")
            folders.add(folder.casefold())
            char = character_lib.get_character(folder)
            entry.update(name=char["name"], description=char["description"])
            if image and image not in char["images"]:
                raise ValueError("角色图片已变更，请重新选择")
        if image:
            if (Path(image).name != image or any(x in image for x in (":","/","\\"))
                    or Path(image).suffix.lower() not in character_lib.IMAGE_EXTS):
                raise ValueError("参考图名称或格式无效")
            if folder:
                path = _file(Path(config.CHARACTER_LIB_DIR) / folder, image)
            else:
                root = config.UPLOAD_DIR if (Path(config.UPLOAD_DIR)/image).is_file() else config.REFS_DIR
                path = _file(root, image)
            paths.append(str(path))
            entry["picture"] = len(paths)
            entry["sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
        entries.append(entry)
    return entries, paths


def fingerprint(entries):
    return hashlib.sha256(json.dumps(entries, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def appearance_file(entry):
    """Notes belong to this exact image, independent of its position in a draft."""
    digest = entry.get("sha256", "")
    if not re.fullmatch("[0-9a-f]{64}", digest):
        raise ValueError("请选择一张角色参考图")
    path = character_lib.folder_path(entry["folder"]) / f"appearance_{digest}.json"
    if path.is_symlink():
        raise ValueError("图像细节文件无效")
    return path


def appearance(entry):
    path = appearance_file(entry)
    if not path.is_file():
        return ""
    try:
        note = json.loads(path.read_text(encoding="utf-8-sig"))["detail"]
        if isinstance(note, str) and len(note) <= 400:
            return " ".join(note.split())
    except (ValueError, OSError, TypeError, KeyError):
        pass
    raise ValueError("无法读取图像细节，请在角色仓库核对 " + path.name)


def appearance_lines(entries):
    # Subjects count text-only roles too, while pictures also count locations.
    lines = []
    for number, entry in enumerate((e for e in entries if e["kind"] == "char"), 1):
        if not entry.get("folder") or not entry.get("picture"):
            continue
        detail = appearance(entry)
        source = f"<Subject {number}> {entry['name']} = <Picture {entry['picture']}>"
        lines.append(f"Visual match: {source}. {detail or 'Preserve silhouette, proportions, materials and fine details.'}")
    return lines


def for_count(count, kinds=None):
    return [{"kind": kind, "picture": i, "name": "", "description": "", "folder": ""}
            for i, kind in enumerate(kinds or ["char"]*count, 1)]


def definitions(entries, theme=""):
    """Stable numbered subject bindings. Environment images do not create characters."""
    people = [e for e in entries if e["kind"] == "char"]
    named = [e["name"] for e in people if e["name"]]
    use_default = not named and config.CHARACTER_NAME in theme
    rows = []
    if not people and use_default:
        people = [{"name": config.CHARACTER_NAME, "description": "", "picture": None}]
    for i, char in enumerate(people, 1):
        name = char["name"] or (config.CHARACTER_NAME if i == 1 and use_default else f"Subject {i}")
        pic = char["picture"]
        source = f" in <Picture {pic}>" if pic else ""
        facts = [char["description"].strip()]
        if name == config.CHARACTER_NAME:
            facts.append(config.CHARACTER_ANCHOR)
        rows.append(f"<Subject {i}> is {name}{source}. " + " ".join(x for x in facts if x))
    for item in entries:
        if item["kind"] == "env":
            rows.append(f"<Subject {len(rows)+1}> is the location in <Picture {item['picture']}>, retaining lighting and layout only.")
    return [x.strip() for x in rows]


def bind(script, entries, theme=""):
    """Use actual library metadata even for raw, edited or externally written prompts."""
    if not script.strip():
        raise ValueError("提示词不能为空")
    count = sum(e["picture"] is not None for e in entries)
    if any(int(i) < 1 or int(i) > count for i in PICTURE.findall(script)):
        raise ValueError("剧本引用了不存在的图片编号，请检查参考图和剧本")
    if not any(c.get("folder") for c in entries):
        return script
    facts = definitions(entries, theme)
    if all(line in script for line in facts):
        return script
    block = "\n".join(facts)
    if re.match(r"^\s*subject_definitions:\s*", script, re.I):
        # Keep the user's extra details and put canonical metadata first.
        rest = re.sub(r"^\s*subject_definitions:\s*", "", script, count=1, flags=re.I)
        rest = "\n".join(s for s in rest.splitlines() if s.strip() not in facts)
        return "subject_definitions:\n" + block + "\n" + rest
    return "subject_definitions:\n" + block + "\n\ndetailed_description:\n" + script
