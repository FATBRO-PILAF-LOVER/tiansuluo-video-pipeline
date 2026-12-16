# -*- coding: utf-8 -*-
"""模块 4：FFmpeg 拼接 — 按镜头顺序把片段合成完整成片

做法：
1. 先统一所有片段规格（分辨率、帧率、编码），避免拼接花屏/报错。
2. 用 concat demuxer 按 shot_id 顺序拼接。
"""

import os
import subprocess
import time
import tempfile
import re

import config


def _ffmpeg_path():
    """返回 ffmpeg 可执行路径。若不在 PATH，抛错提示安装。"""
    import shutil
    p = shutil.which("ffmpeg")
    if not p:
        try:
            from imageio_ffmpeg import get_ffmpeg_exe
            return get_ffmpeg_exe()
        except (ImportError, RuntimeError) as exc:
            raise FileNotFoundError("请安装 FFmpeg 或 imageio-ffmpeg 后再提交故事") from exc
    return p


def _run(cmd: list, cwd=None):
    r = subprocess.run(cmd, cwd=cwd, capture_output=True, encoding="utf-8", errors="replace")
    if r.returncode:
        raise RuntimeError("FFmpeg 拼接失败 " + r.stderr[-260:])
    return r


def _streams(ffmpeg, path):
    result = subprocess.run([ffmpeg, "-hide_banner", "-i", path], capture_output=True,
                            encoding="utf-8", errors="replace")
    size = re.search(r"Video:.*?\b(\d{2,5})x(\d{2,5})\b", result.stderr)
    if not size:
        raise ValueError("无法读取分段的视频轨")
    return int(size[1]), int(size[2]), "Audio:" in result.stderr


def concat_shots(shot_paths, output_path=None, fps=24, width=None, height=None):
    """默认沿用第一段的尺寸，为没有音轨的片段补静音。"""
    ffmpeg = _ffmpeg_path()
    if not shot_paths:
        raise ValueError("没有可拼接的片段")
    if output_path is None:
        output_path = f"{config.FINAL_DIR}/成片_{time.time_ns()}.mp4"
    with tempfile.TemporaryDirectory(dir=config.OUTPUTS_DIR) as tmp:
        names = []
        for i, path in enumerate(shot_paths):
            w, h, audio = _streams(ffmpeg, path)
            width, height = width or w, height or h
            inputs = ["-i", path]
            if not audio:
                inputs += ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo"]
            name = f"part{i}.mp4"
            _run([ffmpeg, "-nostdin", *inputs, "-map", "0:v:0", "-map", "0:a:0" if audio else "1:a:0",
                  "-vf", f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
                         f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1",
                  "-r", str(fps), "-c:v", "libx264", "-pix_fmt", "yuv420p",
                  "-c:a", "aac", "-ar", "48000", "-ac", "2", "-af", "apad", "-shortest",
                  os.path.join(tmp, name)])
            names.append(name)
        manifest = os.path.join(tmp, "files.txt")
        with open(manifest, "w", encoding="utf8") as f:
            for name in names:
                f.write(f"file '{name}'\n")
        _run([ffmpeg, "-y", "-f", "concat", "-i", "files.txt", "-c", "copy", "-movflags",
              "+faststart", os.path.abspath(output_path)], cwd=tmp)
    return output_path


if __name__ == "__main__":
    import glob
    shots = sorted(glob.glob(f"{config.OUTPUTS_DIR}/shot_*.mp4"))
    print("待拼接片段:", shots)
    if shots:
        out = concat_shots(shots)
        print("成片输出:", out)
