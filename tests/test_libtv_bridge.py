"""LibTV transport tests use synthetic CLI responses and isolated local files."""
import json
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock

from tests.support import Isolated
import libtv


class LibTVBridge(Isolated):
    def setUp(self):
        super().setUp()
        self.binary = self.root / "cli"
        self.binary.write_bytes(b"simulated")
        self.swap(libtv, "executable", lambda: str(self.binary))
        self.swap(libtv, "_cached_model", None)
        self.swap(libtv, "_env", lambda: {})
        self.raw_run = libtv.run
        self.swap(libtv, "run", self.reply)
        self.calls = []
        self.props = dict(
            resolution={"enum": [{"value": "720p"}, "private-data"]},
            ratio={"enum": ["9:16", "private-data"]}, duration=dict(min=4, max=8),
            modeType={"items": {"image2video": [1, 2]}})

    def reply(self, command, target, **kwargs):
        self.calls.append(command)
        if command == "project":
            return json.dumps({"projectUuid": target, "name": "private-data"})
        self.assertEqual((command, target), ("model", libtv.MODEL_KEY))
        return json.dumps({"schema": {"modelName": libtv.MODEL_NAME, "properties": self.props},
                           "account": "private-data"})

    def check(self, target="test-project", quality="standard", ratio="9:16", seconds=5, images=1):
        libtv.preflight(target, quality, ratio, [seconds], images)

    def test_recheck_canvas_and_inputs_on_cache_hit(self):
        self.check()
        self.check(target="other-project")
        for kwargs in (dict(quality="high"), dict(ratio="1:1"), dict(seconds=9), dict(images=3)):
            with self.assertRaisesRegex(ValueError, "模型规格"):
                self.check(**kwargs)
        self.assertEqual(self.calls, ["project", "model"] + ["project"] * 5)
        for word in ("private-data", "test-project", "other-project"):
            self.assertNotIn(word, repr(libtv._cached_model))

    def test_expiry_login_and_cli_change(self):
        now = 123
        self.swap(libtv, "time", Mock(monotonic=lambda: now))
        self.check()
        now += libtv._MODEL_TTL
        self.check()
        self.binary.write_bytes(b"updated binary")
        self.check()
        self.swap(libtv, "_login", object())
        self.check()
        self.swap(libtv, "run", Mock(side_effect=self.reply))
        self.check()
        self.assertEqual(self.calls, ["project", "model"] * 5)

    def test_failed_model_lookup_is_not_cached(self):
        self.props["duration"]["max"] = "bad"
        with self.assertRaisesRegex(ValueError, "模型规格"):
            self.check()
        self.props["duration"]["max"] = 7
        self.check()
        self.assertEqual(self.calls, ["project", "model"] * 2)

    def test_concurrent_checks_share_only_public_limits(self):
        ready = threading.Barrier(3)

        def reply(command, *args, **kwargs):
            if command == "project":
                ready.wait(timeout=10)
            return self.reply(command, *args, **kwargs)

        self.swap(libtv, "run", reply)
        with ThreadPoolExecutor(max_workers=3) as pool:
            list(pool.map(self.check, ("a", "b", "c")))
        self.assertEqual(self.calls.count("project"), 3)
        self.assertEqual(self.calls.count("model"), 1)

    def test_empty_project_list_is_distinct_from_failed_lookup(self):
        run = Mock(side_effect=[b'{"projectMetaList":[]}', b'{"error":"private-data"}'])
        self.swap(libtv, "run", run)
        self.assertEqual(libtv.projects(), [])
        with self.assertRaisesRegex(ValueError, "项目列表") as caught:
            libtv.projects()
        self.assertNotIn("private-data", str(caught.exception))

    def test_write_timeout_redacts_unconfirmed_command_and_never_retries(self):
        command = Mock(side_effect=subprocess.TimeoutExpired("private-data", 90))
        self.swap(libtv, "run", self.raw_run)
        self.swap(subprocess, "run", command)
        with self.assertRaisesRegex(RuntimeError, "回执超时") as caught:
            libtv.create("test", "shot", [], "private-data", 5, "9:16", "standard", 0)
        self.assertNotIn("private-data", str(caught.exception))
        command.assert_called_once()
        self.assertNotIn("--run", command.call_args.args[0])

    def test_explicit_failure_receipt_stops_writes_without_leaking_api_output(self):
        run = Mock(side_effect=[b'{"success":false,"error":"private-data"}',
                                b'{"ok":true,"projectUuid":"private-data"}', b"OK"])
        self.swap(libtv, "run", run)
        with self.assertRaisesRegex(RuntimeError, "未确认写入") as upload:
            libtv.upload("test", "image", b"fake", 0)
        with self.assertRaisesRegex(RuntimeError, "回执的项目") as node:
            libtv.create("test", "shot", [], "test", 5, "9:16", "standard", 0)
        self.assertNotIn("private-data", str(upload.exception) + str(node.exception))
        libtv.create("test", "another", [], "test", 5, "9:16", "standard", 1)
        self.assertEqual(run.call_count, 3)

    def test_download_timeout_and_local_errors_leave_existing_file_alone(self):
        target = self.root / "old.mp4"
        target.write_bytes(b"old")

        def receive(*args, **kwargs):
            (Path(args[args.index("-o") + 1]) / "clip.mp4").write_bytes(b"fake")

        self.swap(libtv, "run", Mock(side_effect=libtv._CliTimeout("private-data")))
        with self.assertRaisesRegex(RuntimeError, "超时"):
            libtv.download("test", "shot", target)
        self.swap(libtv, "run", receive)
        self.swap(libtv.media, "inspect_clip", Mock(side_effect=[FileNotFoundError(), {"frames": 4}]))
        self.swap(libtv, "publish", Mock(side_effect=PermissionError("private-data")))
        for message in ("FFmpeg", "磁盘空间"):
            with self.assertRaisesRegex(RuntimeError, message) as caught:
                libtv.download("test", "shot", target)
            self.assertNotIn("private-data", str(caught.exception))
        self.assertEqual(target.read_bytes(), b"old")

    def test_download_verifies_once_before_publication(self):
        destination = self.root / "out.mp4"
        destination.write_bytes(b"old")
        files = []

        def receive(*args, **kwargs):
            self.assertEqual(args[0], "download")
            for name in files:
                (Path(args[args.index("-o") + 1]) / name).write_bytes(b"new")

        self.swap(libtv, "run", receive)
        inspect = Mock(side_effect=[ValueError("private-data"), {"frames": 12}])
        self.swap(libtv.media, "inspect_clip", inspect)
        for files, message in (([], "尚无"), (["group.zip"], "其他格式"),
                               (["a.mp4", "b.mp4"], "多份"), (["a.mp4"], "无法解码")):
            with self.assertRaisesRegex(RuntimeError, message) as caught:
                libtv.download("test", "shot", destination)
            self.assertNotIn("private-data", str(caught.exception))
            self.assertEqual(destination.read_bytes(), b"old")
        files = ["complete.MP4"]
        self.assertEqual(libtv.download("test", "shot", destination), {"frames": 12})
        self.assertEqual(destination.read_bytes(), b"new")
        self.assertEqual(inspect.call_count, 2)
