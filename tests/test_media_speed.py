"""Synthetic MP4s only. Run python -m tests.test_media_speed --benchmark for local timings."""
from array import array
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from tests.support import media


class MediaAssembly(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        work = tempfile.TemporaryDirectory()
        cls.addClassCleanup(work.cleanup)
        cls.root = Path(work.name)
        cls.ff = media._ffmpeg_path()
        cls.one = cls.shot("第一段 '01'", 0, sound=0.25)
        cls.two = cls.shot("第二段", 90, sound=0.63)
        cls.paths = [cls.one, cls.two]
        cls.clips = [media.inspect_clip(path) for path in cls.paths]

    @classmethod
    def shot(cls, name, hue, sound=None, fps=24, profile="high"):
        path = cls.root / (name + ".mp4")
        args = [cls.ff, "-nostdin", "-loglevel", "error", "-f", "lavfi", "-i",
                f"testsrc2=s=160x96:rate={fps}:duration=0.5"]
        if sound:
            args += ["-f", "lavfi", "-i", f"sine=f=440:duration={sound}", "-c:a", "aac"]
        subprocess.run([*args, "-vf", f"hue=h={hue}", "-c:v", "libx264", "-profile:v", profile,
                        "-threads", "1", "-pix_fmt", "yuv420p", str(path)], check=True)
        return path

    def output(self, path, *args):
        cmd = [self.ff, "-nostdin", "-loglevel", "error", "-xerror", "-i", str(path), *args, "-"]
        return subprocess.run(cmd, check=True, capture_output=True).stdout

    def test_preserve_packets_and_audio_timing(self):
        target = self.root / "完整.mp4"
        with patch.object(media, "_run", wraps=media._run) as run:
            media.concat_shots(self.paths, target, clips=self.clips)
        self.assertNotIn("libx264", run.call_args.args[0])
        result = media.inspect_clip(target)
        self.assertEqual(result["frames"], 24)
        self.assertEqual(media.chapter_starts(self.clips, result), [0, 0.5])
        self.assertAlmostEqual(result["seconds"], 1, delta=0.04)
        video = ("-map", "0:v:0", "-c:v", "copy", "-f", "data")
        self.assertEqual(self.output(target, *video), b"".join(self.output(p, *video) for p in self.paths))
        # The short first track must be padded, and the long second track trimmed.
        pcm = array("h", self.output(target, "-map", "0:a:0", "-ac", "1", "-ar", "48000", "-f", "s16le"))
        self.assertAlmostEqual(len(pcm), 48000, delta=1024)
        self.assertGreater(max(pcm[2400:7200]), 500)
        self.assertLess(max(pcm[16800:21600]), 100)
        self.assertGreater(max(pcm[26400:31200]), 500)

    def test_end_frame_is_last_displayed_picture(self):
        args = ("-map", "0:v:0", "-pix_fmt", "rgb24", "-f", "rawvideo")
        frames = self.output(self.one, *args)
        frame = self.output(media.end_frame(self.one), *args)
        self.assertEqual(len(frame), 160*96*3)
        self.assertEqual(frame, frames[-len(frame):])
        self.assertNotEqual(frame, frames[:len(frame)])

    def test_audio_overhang_does_not_lose_the_last_picture(self):
        path = self.shot("long audio", 10, sound=1.25)
        args = ("-map", "0:v:0", "-pix_fmt", "rgb24", "-f", "rawvideo")
        self.assertEqual(self.output(media.end_frame(path), *args), self.output(path, *args)[-160*96*3:])

    def test_mixed_time_bases_at_same_fps_fall_back(self):
        other = self.root / "other-clock.mp4"
        subprocess.run([self.ff, "-nostdin", "-loglevel", "error", "-i", str(self.two),
                        "-c", "copy", "-video_track_timescale", "90000", str(other)], check=True)
        with patch.object(media, "_run", wraps=media._run) as run:
            out = media.concat_shots([self.one, other], self.root / "clocks.mp4")
        self.assertIn("libx264", run.call_args.args[0])
        self.assertEqual(media.inspect_clip(out)["frames"], 24)

    def test_different_avc_headers_require_reencoding(self):
        other = self.shot("baseline", 120, sound=0.5, profile="baseline")
        with patch.object(media, "_run", wraps=media._run) as run:
            out = media.concat_shots([self.one, other], self.root / "profiles.mp4")
        self.assertIn("libx264", run.call_args.args[0])
        self.assertEqual(media.inspect_clip(out)["frames"], 24)

    def test_mixed_timing_and_canvas_use_existing_filters(self):
        other = self.shot("silent", 45, fps=30)
        with patch.object(media, "_run", wraps=media._run) as run:
            out = media.concat_shots([self.one, other], self.root / "normalized.mp4", ratio="1:1")
        self.assertEqual(run.call_count, 1)
        self.assertIn("libx264", run.call_args.args[0])
        info = media.inspect_clip(out)
        self.assertEqual((info["frames"], info["fps"], info["width"], info["height"]), (24, 24, 96, 96))
        self.assertTrue(info["audio"])

    def test_muxer_failure_discards_partial_copy(self):
        original = media._run

        def run(args):
            if "framehash" in args:
                Path(next(x for x in args if x.endswith("copied.mp4"))).write_bytes(b"partial")
                raise RuntimeError("unsupported framehash")
            return original(args)

        with patch.object(media, "_run", side_effect=run) as wrapped:
            out = media.concat_shots(self.paths, self.root / "fallback.mp4", clips=self.clips)
        self.assertEqual(wrapped.call_count, 2)
        self.assertEqual(media.inspect_clip(out)["frames"], 24)
        self.assertFalse(list(self.root.rglob("copied.mp4")))


def benchmark():
    """Alternate the two delivery paths on the same 12 seconds. No cloud or user files."""
    from statistics import median
    from time import perf_counter

    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        paths = [root / f"shot-{i}.mp4" for i in range(3)]
        for i, path in enumerate(paths):
            subprocess.run([media._ffmpeg_path(), "-nostdin", "-loglevel", "error", "-f", "lavfi",
                            "-i", "testsrc2=size=720x1280:rate=24:duration=4", "-f", "lavfi",
                            "-i", f"sine=f={200+i*100}:sample_rate=44100:duration=4", "-vf", f"hue=h={i*30}",
                            "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-threads", "3",
                            "-pix_fmt", "yuv420p", "-c:a", "aac", str(path)], check=True)
        clips = [media.inspect_clip(p) for p in paths]
        timings = {True: [], False: []}
        for i, copy in enumerate((False, True, True, False, False, True)):
            attempt = media._copy_video if copy else lambda *args: None
            with patch.object(media, "_copy_video", attempt), patch.object(media, "_run", wraps=media._run) as run:
                started = perf_counter()
                out = media.concat_shots(paths, root / f"out-{i}.mp4", clips=clips, ratio="9:16")
                elapsed = perf_counter() - started
            if copy and "libx264" in run.call_args.args[0]:
                raise RuntimeError("本机 FFmpeg 已回退到重编码，无法比较两条路径。")
            result = media.inspect_clip(out)
            if result["frames"] != 288 or not result["audio"] or abs(result["seconds"]-12) > 0.04:
                raise RuntimeError("输出帧数、音轨或时长异常。")
            timings[copy].append(elapsed)
            print("保留码流" if copy else "重编码", f"{elapsed:.3f} 秒", flush=True)
        before, after = median(timings[False]), median(timings[True])
        print(f"本机拼接中位耗时为重编码 {before:.3f} 秒、保留码流 {after:.3f} 秒，速度比为 {before/after:.2f}。")


if __name__ == "__main__":
    if sys.argv[1:] == ["--benchmark"]:
        benchmark()
    else:
        unittest.main()
