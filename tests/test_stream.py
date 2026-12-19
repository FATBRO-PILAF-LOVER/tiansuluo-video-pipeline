"""Local-only streaming, request deduplication, and all-or-nothing story drafts."""
from contextlib import nullcontext
import json
import threading
import time
from unittest.mock import MagicMock, patch

from tests.support import Isolated, film, planner, s, requests
import writer


def event(text="", reason=None):
    data = {"choices":[{"delta":{"content":text},"finish_reason":reason}]}
    return ("data: "+json.dumps(data,ensure_ascii=False)).encode("utf8")


def stream(lines):
    r = MagicMock(status_code=200)
    r.headers = {"Content-Type":"text/event-stream"}
    r.iter_lines.return_value = lines
    return r


class LocalProgress(Isolated):
    def setUp(self):
        super().setUp()
        self.swap(writer,"endpoint", lambda uid: nullcontext(("local","http://127.0.0.1:8080/v1","test","")))
        self.raw = json.dumps(film(3),ensure_ascii=False)
        self.swap(s,"_draft_progress",{})
        self.swap(s,"_unsaved_drafts",{})

    def test_draft_reservation_fails_before_request(self):
        path = "/api/drafts/" + "c"*32
        with patch.object(s, "_put_draft", side_effect=OSError("disk full")), \
                patch.object(s, "_write_script") as write:
            reply = self.api.post(path, json={"mode":"single", "theme":"过桥"})
            self.assertEqual(reply.status_code, 507)
            self.assertEqual(self.api.get(path).status_code, 404)
            self.assertFalse(s._drafting)
            write.assert_not_called()

    def test_failed_secondary_text_copy_preserves_single_prompt(self):
        path = "/api/drafts/" + "e"*32
        with patch.object(planner, "generate_script", return_value="小船穿过桥洞") as write, \
                patch.object(planner, "save_script", side_effect=PermissionError("locked")):
            req = {"mode":"single", "theme":"过桥"}
            self.assertEqual(self.api.post(path, json=req).status_code, 200)
            for _ in range(75):
                record = self.api.get(path).json()
                if record["status"] != "writing":
                    break
                time.sleep(.025)
            self.assertEqual(record["status"], "done")
            self.assertEqual(record["result"]["script"], "小船穿过桥洞")
            self.assertIn("save_warning", record["result"])
            self.assertEqual(self.api.post(path, json=req).json(), record)
            write.assert_called_once()

    def test_finished_draft_survives_write_failure_without_new_call(self):
        path = "/api/drafts/" + "d"*32
        payload = {"mode":"single", "theme":"过桥"}
        put = s._put_draft

        def fail_final(target, record):
            if record["status"] != "writing":
                raise PermissionError("file locked")
            put(target, record)

        with patch.object(s, "_write_script", return_value={"script":"小纸船穿过石桥"}) as write:
            with patch.object(s, "_put_draft", side_effect=fail_final):
                self.assertEqual(self.api.post(path, json=payload).status_code, 200)
                for _ in range(75):
                    reply = self.api.get(path).json()
                    if reply["status"] != "writing":
                        break
                    time.sleep(.025)
                self.assertEqual(reply["status"], "done")
                self.assertTrue(reply["storage_error"])
                self.assertEqual(reply["result"]["script"], "小纸船穿过石桥")
                self.assertEqual(self.api.post(path, json=payload).json(), reply)
                self.assertEqual(self.api.post(path, json=dict(payload, theme="别的稿件")).status_code, 409)
            saved = self.api.get(path).json()
            self.assertNotIn("storage_error", saved)
            self.assertEqual(saved["result"], reply["result"])
            self.assertFalse(s._unsaved_drafts)
            self.assertEqual(self.api.get(path).json(), saved)
            write.assert_called_once()

    def test_unsaved_drafts_do_not_get_evicted_by_new_request(self):
        for digit in "abc":
            s._unsaved_drafts[s._draft_file(digit*32)] = {"status":"done","result":{"script":digit}}
        with patch.object(s, "_put_draft", side_effect=OSError("locked")), \
                patch.object(s, "_write_script") as write:
            r = self.api.post("/api/drafts/" + "d"*32, json={"mode":"single","theme":"雨后"})
            self.assertEqual(r.status_code, 507)
            self.assertEqual(len(s._unsaved_drafts), 3)
            write.assert_not_called()
        for digit in "abc":
            self.assertEqual(self.api.get("/api/drafts/" + digit*32).json()["result"]["script"], digit)
        self.assertFalse(s._unsaved_drafts)

    def test_count_only_complete_segments(self):
        data = film(3)
        data["title"] = '花括号 } 与 "segments": [ 和引号'
        data["segments"][0]["action"] = '看向一本画着 { } 的书，往下翻 "一" 页'
        text = json.dumps(data,ensure_ascii=False)
        counts = [planner._finished_segments(text[:i]) for i in range(len(text)+1)]
        self.assertEqual(sorted(counts),counts)
        self.assertEqual(set(counts), {0,1,2,3})

    def test_dropped_and_clipped_responses_never_restart(self):
        for lines in ([event(self.raw)], [event(self.raw,"length")],
                      [b"data: invalid"], [event("", "stop")]):
            response = stream(lines)
            with patch.object(requests.Session,"request",return_value=response) as call:
                with self.assertRaises((ValueError,RuntimeError)):
                    writer.complete("story","theme",on_text=lambda _:None)
                call.assert_called_once()
                response.close.assert_called_once()

    def test_json_only_compatibility_and_no_external_stream(self):
        response = MagicMock(status_code=200)
        response.headers = {"Content-Type":"application/json"}
        response.json.return_value = {"choices":[{"message":{"content":self.raw}}]}
        with patch.object(requests.Session,"request",return_value=response) as call:
            self.assertEqual(writer.complete("s","u",on_text=lambda _:None),self.raw)
            call.assert_called_once()
            self.assertTrue(call.call_args.kwargs["json"]["stream"])
            with patch.object(writer,"endpoint",return_value=nullcontext(
                    ("external","https://writer.invalid/v1","test",""))):
                self.assertEqual(writer.complete("s","u",on_text=lambda _:None),self.raw)
                self.assertNotIn("stream",call.call_args.kwargs["json"])
                self.assertFalse(call.call_args.kwargs["stream"])

    def test_progress_visible_on_refresh_but_no_partial_draft(self):
        stage = threading.Event()
        release = threading.Event()
        stop = self.raw.index('"summary": "小船漂到第1座桥"')

        def messages():
            yield b": keep-alive"
            yield event(self.raw[:stop])
            stage.set()
            release.wait(5)
            yield event(self.raw[stop:])
            yield event("","stop")
            yield b"data: [DONE]"

        response = stream(messages())
        path = "/api/drafts/"+"9"*32
        req = dict(mode="story",outline="阿圆看小船",seconds=5,count=3)
        with patch.object(requests.Session,"request",return_value=response) as call:
            try:
                self.assertEqual(self.api.post(path,json=req).status_code,200)
                self.assertTrue(stage.wait(4))
                progress = self.api.get(path).json()
                self.assertNotIn("result",progress)
                self.assertEqual(progress["progress"],dict(completed=1,total=3,chars=stop))
                self.assertEqual(self.api.post(path,json=req).json(),progress)
                sent = s._draft_file("9"*32).read_text(encoding="utf8")
                self.assertNotIn("progress",sent)
                self.assertNotIn("小船",sent)
            finally:
                release.set()
            for _ in range(60):
                complete = self.api.get(path).json()
                if complete["status"] != "writing":
                    break
                time.sleep(.05)
            self.assertEqual(complete["status"],"done",complete.get("message"))
            self.assertEqual(len(complete["result"]["segments"]),3)
            self.assertNotIn("progress",complete)
            self.assertFalse(s._draft_progress)
            call.assert_called_once()
            response.close.assert_called_once()
            self.assertFalse(s._jobs)
