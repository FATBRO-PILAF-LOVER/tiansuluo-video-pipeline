"""Per-shot directions must survive drafting, reloads and one-click story generation."""
import io
import json
import time
from contextlib import redirect_stderr
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit
from unittest.mock import patch

from tests.support import Isolated, s, planner, requests, FakeRemote, sample
import main


class TimelineTests(Isolated):
    def setUp(self):
        super().setUp()
        self.cues = ["", "纸船停在桥洞外", "纸船从桥下穿过"]
        self.fields = {"outline": "阿圆在岸上看小船过桥", "count": 3, "seconds": 5,
                       "cues": self.cues, "ref_images": [self.actor()]}
        self.remote = FakeRemote([], 3)
        self.swap(requests.Session, "request", self.remote.request)

    def check_writer_request(self):
        self.assertEqual(len(self.remote.writes), 1)
        payload = self.remote.writes[0]["json"]
        user = json.loads(payload["messages"][1]["content"])
        self.assertEqual(user["story_idea"], self.fields["outline"])
        self.assertIn("白色围巾", user["cast_and_location"][0])
        self.assertNotIn("纸船", user["timeline"]["1"])
        self.assertIn("纸船停在桥洞外", user["timeline"]["2"])
        self.assertIn("纸船从桥下穿过", user["timeline"]["3"])

    def test_optional_slots_and_malformed_cues(self):
        self.assertEqual(planner.timeline_cues([" ", "  ", ""], 3), [])
        self.assertEqual(planner.timeline_cues([" ", "  雨  后\n", ""], 3), ["","雨 后",""])
        for cues in [["1"], ["", "x"*161, ""], ["", None, ""]]:
            with self.assertRaises(ValueError):
                planner.timeline_cues(cues, 3)
            for path, extra in (("/api/story/optimize", {}), ("/api/story/generate", {"auto_plan":True}),
                                ("/api/drafts/"+"a"*32, {"mode":"story"})):
                r = self.api.post(path, json={**self.fields, **extra, "cues": cues})
                self.assertIn(r.status_code, (400,422), (path, r.text[:140]))
        self.assertEqual(self.api.post("/api/drafts/"+"b"*32,
            json={"mode":"single", "theme":"桥", "cues":["桥"]}).status_code, 400)
        self.assertFalse(self.remote.writes)
        self.assertFalse(self.remote.posts)
        self.assertFalse(s._jobs)

    def test_draft_and_idempotent_reload(self):
        path = "/api/drafts/"+"a"*32
        req = dict(self.fields, mode="story")
        self.assertEqual(self.api.post(path, json=req).status_code, 200)
        for _ in range(80):
            rec = self.api.get(path).json()
            if rec["status"] != "writing":
                break
            time.sleep(.05)
        self.assertEqual(rec["status"], "done", rec.get("message"))
        self.assertEqual(self.api.post(path, json=req).json(), rec)
        self.assertEqual(self.api.post(path, json=dict(req,cues=["漂到桥边","",""])).status_code,409)
        self.check_writer_request()
        self.assertFalse(self.remote.posts)

    def test_rc4_draft_digest_does_not_change(self):
        key = "7"*32
        body = {"mode":"single", "theme":"春天"}
        # Frozen before long_story was added. Serialising today's model would hide regressions.
        digest = "a9ea0b82a77c779829fe53cc48de295e0f8a8d9b1e0e3eab1dd4d0a1861dec2f"
        old = dict(digest=digest, status="done", result={"script":"原稿"})
        s._put_draft(s._draft_file(key),old)
        self.assertEqual(self.api.post("/api/drafts/"+key, json=body).json(),old)
        self.assertFalse(self.remote.writes)

    def test_cues_before_gpu_and_chapter_resume(self):
        self.remote.clips = [sample(self.root/"blue.mp4", "blue"), sample(self.root/"red.mp4", "red")]
        key = "c"*32
        body = dict(self.fields, auto_plan=True, request_id=key, transition="auto")
        self.assertEqual(self.api.post("/api/story/generate",json=body).status_code,200)
        result = self.wait_job(key,"done")
        self.check_writer_request()
        self.assertEqual(len(self.remote.posts),3)
        self.assertEqual(result["cues"],self.cues)
        self.assertEqual(result["chapter_starts"],[0,.5,1])
        s._jobs.clear()
        s._restore_jobs()
        self.assertEqual(self.api.get("/api/generate/"+key).json()["cues"],self.cues)
        self.assertEqual(self.api.post("/api/story/generate",json=body).json()["status"],"done")
        self.assertEqual(self.api.post("/api/story/generate",json=dict(body,cues=[])).status_code,409)
        self.assertEqual(len(self.remote.posts),3)

    def test_cli_shot_selection_is_one_based(self):
        with redirect_stderr(io.StringIO()):
            args = main.arguments(["过桥", "--story", "3", "--cue", "2", "靠近桥", "--cue", "3", "过桥", "--write-only"])
            with patch.object(main, "request", side_effect=[{"characters":[]},{"status":"done"}]) as call:
                main.execute(args, None)
            self.assertEqual(call.call_args.args[2]["cues"], ["","靠近桥","过桥"])
            for invalid in [["--cue","0","启程"],["--cue","4","靠岸"],
                            ["--cue","1","等待","--cue","1","启程"],["--cue","1"," "]]:
                with self.assertRaises(SystemExit):
                    main.arguments(["过桥","--story","3","--write-only",*invalid])

    def test_starter_cli_preview_then_submit_fixed_board_once(self):
        board = Path(__file__).resolve().parents[1] / "static" / "river-story.json"
        flags = ["--board", str(board)]
        calls = []

        def send(method, url, json, **options):
            path = urlsplit(url).path
            self.assertFalse(options["allow_redirects"])
            calls.append(path)
            return self.api.request(method, path, json=json)

        client = SimpleNamespace(request=send)
        draft = main.execute(main.arguments(flags), client)
        self.assertEqual(calls, ["/api/story/review"])
        self.assertEqual(draft, main.read_board(board))
        self.assertFalse(s._jobs or self.remote.posts or self.remote.writes)
        self.assertEqual(len(draft["segments"]), 3)
        self.assertFalse(draft["ref_images"])
        for left, right in zip(draft["segments"], draft["segments"][1:]):
            self.assertEqual(left["ending"], right["opening"])
        self.remote.clips = [sample(self.root/"red.mp4", "red")]
        key = "d"*32
        args = main.arguments([*flags, "--generate", "--request-id", key])
        with redirect_stderr(io.StringIO()):
            main.execute(args, client)
            result = self.wait_job(key, "done")
            self.assertEqual(main.execute(args, client)["status"], "done")
        self.assertFalse(self.remote.writes)
        self.assertEqual(len(self.remote.posts), 3)
        self.assertEqual(result["segments"], draft["segments"])
        self.assertEqual(result["cues"], draft["cues"])

    def test_cli_board_conflicting_flags_and_invalid_files(self):
        with redirect_stderr(io.StringIO()):
            for extra in [["另一个故事"], ["--story","3"], ["--seconds","7"], ["--job","a"*32],
                          ["--write-only"], ["--ratio","9:16"], ["--character","阿圆"],
                          ["--raw","--generate"], ["--request-id","b"*32]]:
                with self.assertRaises(SystemExit):
                    main.arguments(["--board","story.json",*extra])
        temp = self.root / "test.json"
        for raw in [b"", b"[]", b"{}", b"{", b" "*(1024*1024+1), b"\xff"]:
            temp.write_bytes(raw)
            with self.assertRaises(ValueError):
                main.execute(main.arguments(["--board", str(temp), "--generate"]), None)
        self.assertFalse(s._jobs or self.remote.posts or self.remote.writes)
