# -*- coding: utf-8 -*-
"""模块 4：FFmpeg 拼接 — 按镜头顺序把片段合成完整成片

做法：
1. 相同画幅、固定帧率的兼容 H.264 片段可直接保留原始视频码流。
2. 其他素材统一画幅与帧率，使用 concat 滤镜一次编码。
3. 两种路径都逐段对齐音频采样数。
"""

import os
import subprocess
import time
import tempfile
import re
from pathlib import Path

import config
from local_files import publish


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


def inspect_clip(path):
    """Check the entire video stream without requiring a separate ffprobe install."""
    ff = _ffmpeg_path()
    result = subprocess.run([ff, "-nostdin", "-hide_banner", "-xerror", "-filter_threads", "1", "-i", str(path),
                             "-map", "0:v:0", "-map", "0:a:0?", "-progress", "pipe:1",
                             "-nostats", "-f", "null", "-"], capture_output=True,
                            encoding="utf-8", errors="replace")
    size = re.search(r"Video:.*?\b(\d{2,5})x(\d{2,5})\b", result.stderr)
    frames = re.findall(r"(?m)^frame=\s*(\d+)", result.stdout)
    fps = re.search(r"Video:.*?([\d.]+) fps", result.stderr)
    times = re.findall(r"out_time_us=(\d+)", result.stdout)
    if result.returncode or not size or not frames or not times or not int(frames[-1]):
        raise ValueError("视频缺少可解码画面或未下载完整，请按原任务编号重新取回")
    return {"width": int(size[1]), "height": int(size[2]), "frames": int(frames[-1]),
            "seconds": round(int(times[-1])/1_000_000, 3), "fps": float(fps[1]) if fps else 0,
            "audio": "Audio:" in result.stderr, "bytes": os.path.getsize(path)}


def matches_aspect(info, ratio):
    x, y = map(int, ratio.split(":"))
    return abs(info["width"] * y / (info["height"] * x) - 1) < .045


AUDIO_FORMATS = {".wav": "wav", ".mp3": "mp3", ".flac": "flac", ".m4a": "mov"}


def replace_audio(source, track, output_path):
    """Create a separate edition, copying video packets and matching the audio to the cut."""
    fmt = AUDIO_FORMATS.get(os.path.splitext(track)[1].lower())
    if not fmt or os.path.exists(output_path):
        raise ValueError("请选择支持的本地音频和新的输出文件")
    before = inspect_clip(source)
    length = before["frames"] / before["fps"] if before["fps"] else before["seconds"]
    samples = round(length * 48000)
    if samples <= 0:
        raise ValueError("原片时长无效")
    filters = (f"aresample=48000,aformat=channel_layouts=stereo,apad,atrim=end_sample={samples},"
               f"asetpts=N/SR/TB,afade=t=out:ss={max(0, samples-4800)}:ns=4800")
    with tempfile.TemporaryDirectory(dir=os.path.dirname(os.path.abspath(output_path))) as tmp:
        target = os.path.join(tmp, "scored.mp4")
        # Force a known local demuxer. Never let an uploaded playlist select remote inputs.
        args = [_ffmpeg_path(), "-nostdin", "-hide_banner", "-loglevel", "error", "-xerror",
                "-protocol_whitelist", "file", "-i", os.fspath(source),
                "-protocol_whitelist", "file", "-f", fmt, "-i", os.fspath(track),
                "-map", "0:v:0", "-map", "1:a:0", "-map_metadata", "-1", "-map_chapters", "-1",
                "-c:v", "copy", "-af", filters, "-c:a", "aac", "-b:a", "192k",
                "-movflags", "+faststart", target]
        try:
            subprocess.run(args, check=True, capture_output=True, timeout=120)
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
            raise ValueError("无法读取音轨，请先导出为 WAV、MP3、M4A 或 FLAC") from exc
        after = inspect_clip(target)
        if (not after["audio"] or abs(after["seconds"] - length) > .1
                or any(before[k] != after[k] for k in ("width", "height", "frames"))):
            raise ValueError("配乐版与原片时长或画面不符，已保留原片")
        publish(target, output_path)
        return after


def end_frame(path):
    """Extract the last decodable frame, without changing the source clip."""
    base = os.path.splitext(path)[0] + "_end"
    result = base + ".png"
    with tempfile.TemporaryDirectory(dir=os.path.dirname(os.path.abspath(result))) as work:
        tmp = os.path.join(work, "end.png")
        # Reverse only the final half-second. Encode a single PNG instead of rewriting
        # it once per decoded frame. Preserve B-frame presentation order.
        ff = _ffmpeg_path()
        output = ["-frames:v", "1", "-update", "1", tmp]
        _run([ff, "-nostdin", "-sseof", "-0.5", "-i", path,
              "-map", "0:v:0", "-an", "-vf", "reverse", *output])
        if not os.path.isfile(tmp) or not os.path.getsize(tmp):
            # The audio may outlast the picture. Seeking from the container's
            # end can succeed without emitting any video at all.
            last = inspect_clip(path)["frames"] - 1
            _run([ff, "-nostdin", "-y", "-i", path, "-map", "0:v:0", "-an",
                  "-vf", f"trim=start_frame={last}", *output])
        if not os.path.isfile(tmp) or not os.path.getsize(tmp):
            raise RuntimeError("无法提取上一段的尾帧")
        publish(tmp, result)
    return result


def delivery_size(width, height, ratio=None):
    """Return an exact even-pixel canvas inside the first source; never stretch footage."""
    if not ratio:
        return width - width % 2, height - height % 2
    if ratio not in ("9:16", "16:9", "1:1"):
        raise ValueError("画幅无效")
    x, y = map(int, ratio.split(":"))
    multiple = min(width // x, height // y) // 2 * 2
    if not multiple:
        raise ValueError("画面过小，无法适配目标画幅")
    return x * multiple, y * multiple


def _output_frames(clip, fps):
    duration = clip["frames"] / clip["fps"] if clip.get("fps") else clip["seconds"]
    return max(1, round(fps * duration))


def chapter_starts(clips, media):
    """Derive chapter offsets from the exact frame counts used by concat_shots.

    Older records may lack timing metadata. Never guess a cut from requested seconds.
    """
    if not media or not clips or len(clips) < 2:
        return []
    try:
        fps = media["fps"]
        if fps <= 0:
            return []
        offsets, cursor = [], 0
        for clip in clips:
            offsets.append(cursor / fps)
            cursor += _output_frames(clip, fps)
        return offsets if cursor == media["frames"] else []
    except (KeyError, AttributeError, ValueError, TypeError, OverflowError):
        return []


def _same_packets(result, clips, width, height, fps):
    """Require equal AVC headers, exact CFR and every source packet in order."""
    counts = [c["frames"] for c in clips]
    count = len(counts) + 1  # Original streams followed by the concat demuxer's stream.
    inputs = result.stderr.partition("Stream mapping:")[0]
    formats = re.findall(r"Video: h264 .*?\(avc1 / .*?\), (yuv420p\([^)]*progressive\))", inputs)
    if "displaymatrix" in inputs.lower() or len(formats) != count or len(set(formats)) != 1:
        return False
    data = result.stdout
    headers = re.findall(r"(?m)^#extradata \d+,\s*[1-9]\d*, ([0-9a-f]{64})$", data)
    clocks = re.findall(r"(?m)^#tb \d+: 1/(\d+)$", data)
    if (len(re.findall(r"(?m)^#codec_id \d+: h264$", data)) != count or
            len(headers) != count or len(set(headers)) != 1 or
            len(clocks) != count or len(set(clocks)) != 1 or
            len(re.findall(r"(?m)^#sar \d+: 1/1$", data)) != count or
            len(re.findall(rf"(?m)^#dimensions \d+: {width}x{height}$", data)) != count):
        return False
    tick, remainder = divmod(int(clocks[0]), fps)
    if not tick or remainder:
        return False
    streams = [[] for _ in range(count)]
    for row in data.splitlines():
        if row.startswith("#"):
            continue
        index, dts, pts, duration, _, digest = row.split(",")
        if int(duration) != tick:
            return False
        streams[int(index)].append((int(dts), int(pts), digest.strip()))
    # DTS need not equal PTS (B-frames). Check both timelines, including at cuts.
    start = streams[0][0][0]
    offset = 0
    expected = []
    for packets, frames in zip(streams[:-1], counts):
        if len(packets) != frames or sorted(p[1] for p in packets) != list(range(0, frames*tick, tick)):
            return False
        for i, (dts, pts, digest) in enumerate(packets):
            if dts != start + i*tick:
                return False
            expected.append((dts+offset, pts+offset, digest))
        offset += frames*tick
    return streams[-1] == expected


def _copy_video(ffmpeg, paths, clips, width, height, fps, audio_filters, work):
    """Try a packet-preserving join. An unsupported muxer or uncertain match falls back."""
    if fps <= 0 or any((c["width"], c["height"], c.get("fps"), c["audio"]) !=
                       (width, height, fps, clips[0]["audio"]) for c in clips):
        return None
    manifest = ["ffconcat version 1.0"]
    inputs = []
    for path, clip in zip(paths, clips):
        name = Path(path).absolute().as_posix()
        if not name.lower().endswith(".mp4") or "\n" in name or "\r" in name:
            return None
        quoted = name.replace("'", "'\\''")
        manifest.extend([f"file 'file:{quoted}'", f"duration {clip['frames']/fps:.9f}"])
        inputs.extend(["-protocol_whitelist", "file", "-f", "mov", "-i", name])
    listing = Path(work)/"shots.ffconcat"
    target = Path(work)/"copied.mp4"
    n = len(paths)
    # Inspect the compressed packets while muxing. No ffprobe dependency and no
    # extra decoding. A separate input per shot keeps the existing audio edits.
    maps = [item for i in range(n+1) for item in ("-map", f"{i}:v:0")]
    try:
        listing.write_text("\n".join(manifest)+"\n", encoding="utf8")
        result = _run([ffmpeg, "-nostdin", "-hide_banner", "-nostats", "-xerror", "-copyts", *inputs,
                       "-protocol_whitelist", "file", "-safe", "0", "-auto_convert", "0",
                       "-f", "concat", "-i", str(listing), "-filter_complex_threads", "2",
                       "-filter_complex", ";".join(audio_filters), "-map", f"{n}:v:0", "-map", "[a]",
                       "-map_metadata", "-1", "-map_chapters", "-1", "-c:v", "copy",
                       "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(target),
                       *maps, "-c:v", "copy", "-f", "framehash", "-hash", "sha256", "pipe:1"])
        if _same_packets(result, clips, width, height, fps):
            return target
    except (RuntimeError, OSError, ValueError, IndexError):
        pass
    return None


def concat_shots(shot_paths, output_path=None, fps=24, width=None, height=None, *, ratio=None, clips=None):
    """Preserve compatible H.264 video or normalize once. Always align the audio per shot."""
    ffmpeg = _ffmpeg_path()
    if not shot_paths:
        raise ValueError("没有可拼接的片段")
    clips = clips or [inspect_clip(p) for p in shot_paths]
    if len(clips) != len(shot_paths):
        raise ValueError("分段信息不匹配")
    if output_path is None:
        output_path = f"{config.FINAL_DIR}/成片_{time.time_ns()}.mp4"
    width, height = delivery_size(width or clips[0]["width"], height or clips[0]["height"], ratio)
    fps, rate = int(fps), 48000
    inputs, video_filters, audio_filters = [], [], []
    for i, (path, info) in enumerate(zip(shot_paths, clips)):
        inputs += ["-threads", "2", "-i", os.fspath(path)]
        # H3 rounds to multiples of 32. Crop slight excess; letterbox larger differences.
        delta = abs(info["width"] * height / (info["height"] * width) - 1)
        fit = (f"scale={width}:{height}:force_original_aspect_ratio=increase:flags=lanczos,"
               f"crop={width}:{height}" if delta < .05 else
               f"scale={width}:{height}:force_original_aspect_ratio=decrease:flags=lanczos,"
               f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2")
        frames = _output_frames(info, fps)
        samples = round(frames * rate / fps)
        video_filters.append(f"[{i}:v:0]setpts=PTS-STARTPTS,fps={fps},{fit},setsar=1,format=yuv420p,"
                             f"tpad=stop=1:stop_mode=clone,trim=end_frame={frames},setpts=N/({fps}*TB)[v{i}]")
        source = f"[{i}:a:0]aresample={rate}" if info["audio"] else f"anullsrc=r={rate}:cl=stereo"
        audio_filters.append(f"{source},aformat=channel_layouts=stereo,apad,atrim=end_sample={samples},"
                             f"asetpts=N/SR/TB,afade=t=in:ns=288,afade=t=out:ss={max(0,samples-288)}:ns=288[a{i}]")
    n = len(clips)
    video_filters.append("".join(f"[v{i}]" for i in range(n)) + f"concat=n={n}:v=1:a=0[v]")
    audio_filters.append("".join(f"[a{i}]" for i in range(n)) + f"concat=n={n}:v=0:a=1[a]")
    folder = os.path.dirname(os.path.abspath(output_path))
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        copied = _copy_video(ffmpeg, shot_paths, clips, width, height, fps, audio_filters, tmp)
        if copied:
            publish(copied, output_path)
            return output_path
    # Release any partial copy before allocating space for the normal encode.
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        target = os.path.join(tmp, "joined.mp4")
        filters = video_filters + audio_filters
        # Leave room for input decoding, filters and the rest of the workbench.
        cpus = getattr(os, "process_cpu_count", os.cpu_count)() or 1
        encoder_threads = "6" if cpus >= 12 and width * height >= 1280 * 720 else "4"
        _run([ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", *inputs,
              "-filter_complex_threads", "2", "-filter_complex", ";".join(filters),
              "-map", "[v]", "-map", "[a]", "-c:v", "libx264", "-crf", "16",
              "-preset", "veryfast", "-threads", encoder_threads, "-pix_fmt", "yuv420p",
              "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", target])
        publish(target, output_path)
    return output_path


if __name__ == "__main__":
    import glob
    shots = sorted(glob.glob(f"{config.OUTPUTS_DIR}/shot_*.mp4"))
    print("待拼接片段:", shots)
    if shots:
        out = concat_shots(shots)
        print("成片输出:", out)
