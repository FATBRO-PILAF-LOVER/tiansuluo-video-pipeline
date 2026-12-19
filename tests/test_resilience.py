"""Transient file locks and transport failures must never repeat a billed request."""
import json
import os
from unittest.mock import MagicMock, patch
from tests.support import Isolated, requests, video
import local_files


class CheckpointTests(Isolated):
    def test_reader_temporarily_blocks_replace(self):
        path = self.root / "session.json"
        path.write_text("{}", encoding="utf-8")
        replace = os.replace
        attempts = []

        def locked(src, dst):
            attempts.append(src)
            if len(attempts) < 3:
                self.assertEqual(json.loads(path.read_text()), {})
                raise PermissionError("busy")
            replace(src, dst)

        with patch("local_files.os.replace", side_effect=locked), patch("local_files.time.sleep"):
            local_files.save_json(path, {"step": "取回"})
        self.assertEqual(len(attempts), 3)
        self.assertEqual(len(set(attempts)), 1)
        self.assertEqual(json.loads(path.read_text(encoding="utf-8")), {"step": "取回"})
        self.assertFalse(list(self.root.glob("*.tmp")))

    def test_persistent_lock_preserves_previous_record(self):
        path = self.root / "session.json"
        local_files.save_json(path, {"id": "keep"})
        with patch("local_files.os.replace", side_effect=PermissionError()), patch("local_files.time.sleep"):
            with self.assertRaises(PermissionError):
                local_files.save_json(path, {"id": "new"})
        self.assertEqual(json.loads(path.read_text()), {"id": "keep"})
        self.assertFalse(list(self.root.glob("*.tmp")))


class ReadTests(Isolated):
    def setUp(self):
        super().setUp()
        self.client = video.ComfyUIClient("http://comfy.invalid")
        self.client.session = MagicMock()

    def test_temporary_download_outage_retries_view_only(self):
        calls = self.client.session
        calls.get.side_effect = [requests.Timeout(), MagicMock(status_code=502),
                                 MagicMock(status_code=200, content=b"ftyp....", headers={})]
        target = self.root / "clip.mp4"
        with patch.object(video.time, "sleep"):
            self.client._download("result.mp4", "", "output", target)
        self.assertEqual(target.read_bytes(), b"ftyp....")
        self.assertEqual(calls.get.call_count, 3)
        self.assertEqual({c.args[0] for c in calls.get.call_args_list}, {"http://comfy.invalid/view"})
        calls.post.assert_not_called()

    def test_access_refusal_does_not_loop(self):
        self.client.session.get.return_value.status_code = 403
        self.client.session.get.return_value.raise_for_status.side_effect = requests.HTTPError()
        with self.assertRaises(requests.HTTPError):
            self.client._download("sample.mp4", "", "output", self.root / "refused.mp4")
        self.client.session.get.assert_called_once()
        self.client.session.post.assert_not_called()

    def test_recovery_rejects_ambiguous_or_invalid_receipts(self):
        calls = self.client.session
        for ids in (["one", "two"], ["../bad"]):
            calls.get.return_value.json.return_value = {
                "queue_running": [[1, pid, {}, {"client_id": "ours"}] for pid in ids],
                "queue_pending": [],
            }
            with self.assertRaises(video.SubmissionUnknown):
                self.client.find_submission("ours")
        calls.post.assert_not_called()
