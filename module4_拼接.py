# -*- coding: utf-8 -*-
"""模块 4：FFmpeg 拼接 — 按镜头顺序把片段合成完整成片

做法：
1. 先统一所有片段规格（分辨率、帧率、编码），避免拼接花屏/报错。
2. 用 concat demuxer 按 shot_id 顺序拼接。
"""

import os
import subprocess
import time

import config


def _ffmpeg_path():
    """返回 ffmpeg 可执行路径。若不在 PATH，抛错提示安装。"""
    import shutil
    p = shutil.which("ffmpeg")
    if not p:
        raise FileNotFoundError(
            "未找到 ffmpeg。请先安装 FFmpeg 并加入 PATH，"
            "或把 ffmpeg.exe 放到 E:\\天素罗\\视频流水线\\ 目录下。"
        )
    return p


def _run(cmd: list):
    print("执行:", " ".join(cmd))
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError("FFmpeg 出错:\n" + r.stderr)
    return r


def concat_shots(shot_paths: list, output_path=None, fps=24, width=768, height=768):
    """把多个片段按顺序拼接成成片。

    shot_paths: 按 shot_id 排序的 mp4 路径列表
    output_path: 输出路径，默认 E:/天素罗/视频流水线/final/成片_时间戳.mp4
    """
    ffmpeg = _ffmpeg_path()
    if not shot_paths:
        raise ValueError("没有可拼接的片段")

    if output_path is None:
        ts = time.strftime("%Y%m%d_%H%M%S")
        output_path = f"{config.FINAL_DIR}/成片_{ts}.mp4"

    # 1. 统一规格：逐个转成标准中间文件
    normalized = []
    tmp_dir = f"{config.OUTPUTS_DIR}/_norm"
    os.makedirs(tmp_dir, exist_ok=True)
    for i, p in enumerate(shot_paths, start=1):
        out = f"{tmp_dir}/n{i:02d}.mp4"
        cmd = [
            ffmpeg, "-y", "-i", p,
            "-vf", f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
                   f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color=black",
            "-r", str(fps),
            "-c:v", "libx264", "-pix_fmt", "yuv420p",
            "-an",  # 阶段A先不处理音频
            out,
        ]
        _run(cmd)
        normalized.append(out)

    # 2. 写 concat 列表
    list_file = f"{tmp_dir}/filelist.txt"
    with open(list_file, "w", encoding="utf-8") as f:
        for n in normalized:
            # concat demuxer 需要转义路径，这里统一用正斜杠
            f.write(f"file '{n.replace(chr(92), '/')}'\n")

    # 3. 拼接
    cmd = [
        ffmpeg, "-y", "-f", "concat", "-safe", "0",
        "-i", list_file,
        "-c", "copy",
        output_path,
    ]
    _run(cmd)

    return output_path


if __name__ == "__main__":
    import glob
    shots = sorted(glob.glob(f"{config.OUTPUTS_DIR}/shot_*.mp4"))
    print("待拼接片段:", shots)
    if shots:
        out = concat_shots(shots)
        print("成片输出:", out)
