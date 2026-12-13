# -*- coding: utf-8 -*-
"""模块 2：提示词组装 — 把编剧剧本 + 参考图打包为模块 3 的输入

经过阶段 A 联调，确认 Zealman 工作流是"一次调用生成一整段连续视频"
（一个 ZealmanH3PickReferenceMedia 节点吃一份完整结构化剧本，内含多个 [Shot]）。

因此本模块不再做"逐镜头转换"，而是：
1. 把模块 1 产出的 Zealman 剧本直接作为最终 prompt（已是目标格式，无需二次改写）
2. 绑定多张参考图（从本地 refs 目录读取，或由调用方显式指定）
3. 打包成模块 3 可用的 item
"""

import os

import config


def list_ref_images() -> list:
    """列出 refs 目录下的所有参考图（按文件名排序）。"""
    if not os.path.isdir(config.REFS_DIR):
        return []
    exts = (".png", ".jpg", ".jpeg", ".webp")
    files = [f for f in os.listdir(config.REFS_DIR)
             if f.lower().endswith(exts)]
    return sorted(files)


def build_item(script: str, duration_sec: int, ref_images: list = None) -> dict:
    """把剧本 + 参考图组装成模块 3 需要的 item。

    返回 dict：
    {
      "shot_id": 1,          # Zealman 一次生成一整段，这里固定为 1
      "prompt": 剧本全文,
      "duration_sec": 总时长,
      "ref_images": [参考图文件名列表]（需已上传到服务器）,
    }
    """
    refs = ref_images if ref_images is not None else list_ref_images()
    return {
        "shot_id": 1,
        "prompt": script,
        "duration_sec": duration_sec,
        "ref_images": refs,
    }


def build_batch(script: str, duration_sec: int, ref_images: list = None) -> list:
    """单段模式：返回只含一个 item 的批次（当前 Zealman 工作流一次生成一整段）。"""
    return [build_item(script, duration_sec, ref_images)]


if __name__ == "__main__":
    refs = list_ref_images()
    print(f"refs 目录参考图（{len(refs)} 张）:")
    for r in refs:
        print(" -", r)
