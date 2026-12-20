"""A higher total is opt-in per request. It must not affect ordinary jobs or recovery."""
import io
import json
import time
from contextlib import redirect_stderr
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import urlsplit

import main
from tests.support import Isolated, FakeRemote, config, film, planner, requests, s, sample, video


class LongStories(Isolated):
    def setUp(self):
        super().setUp()
        self.key = "9" * 32
        self.remote = FakeRemote([], 6)
        self.swap(requests.Session, "request", self.remote.request)
        self.story = dict(outline="从芦苇丛漂到桥外", count=6, seconds=10, long_story=True,
                          cues=["芦苇边", "", "", "", "", "回到阳光下"])
        self.shots = planner._render(film(6), [], 10, "9:16")["segments"]
        self.board = dict(format="tiansuluo.story.v1", story_title="船", outline=self.story["outline"],
                          aspect_ratio="9:16", segments=self.shots)

    def test_opt_in_never_relaxes_shot_count_or_provider_bounds(self):
        caps = self.api.get("/api/capabilities").json()
        self.assertEqual((caps["story_limit"], caps["long_story_limit"], caps["max_story_seconds"]),
                         (48, 60, 24))
        self.assertEqual(planner.shot_lengths(6, 8), [8]*6)
        self.assertEqual(planner.shot_lengths(6, 10, long_story=True), [10]*6)
        with self.assertRaises(ValueError):
            planner.shot_lengths(6, 10)
        for ds in ([24, 25], [10]*5+[11], [9]*5+[3], [7]*7, [8, 9, 10, 11, 12, True]):
            with self.subTest(ds=ds), self.assertRaises(ValueError):
                planner.shot_lengths(len(ds), 6, list(ds), long_story=True)
        with patch.object(config, "STORY_SEGMENT_DURATION_MAX", 8):
            self.assertEqual(self.api.get("/api/capabilities").json()["long_story_limit"], 48)
            with self.assertRaises(ValueError):
                planner.shot_lengths(6, 9, long_story=True)

    def test_invalid_or_missing_opt_in_is_rejected_before_writer_or_gpu(self):
        disabled = {k: v for k,v in self.story.items() if k != "long_story"}
        invalid = [disabled, dict(self.story, durations=[10]*5+[11]), dict(self.story, seconds=11)]
        invalid += [dict(self.story, long_story=x) for x in (False, 1, "true", "false", None)]
        for req in invalid:
            for path, extra in (("/api/story/optimize", {}), ("/api/drafts/"+self.key, {"mode":"story"}),
                                ("/api/story/generate", {"auto_plan":True})):
                r = self.api.post(path, json={**req, **extra})
                self.assertIn(r.status_code, (400, 422), path)
        self.assertEqual(self.api.post("/api/drafts/"+self.key,
            json=dict(mode="single", theme="水滴", long_story=True)).status_code, 400)
        self.assertFalse(s._draft_file(self.key).exists())
        self.assertFalse(s._jobs or self.remote.writes or self.remote.posts)

    def test_mixed_draft_and_portable_board_do_not_grant_permission(self):
        lengths = [8,10,12,8,12,10]
        path = "/api/drafts/"+self.key
        body = dict(self.story, mode="story", durations=lengths, ref_images=[self.actor()])
        self.assertEqual(self.api.post(path, json=body).status_code, 200)
        for _ in range(100):
            record = self.api.get(path).json()
            if record["status"] != "writing":
                break
            time.sleep(.02)
        self.assertEqual(record["status"], "done", record.get("message"))
        shots = record["result"]["segments"]
        self.assertEqual([item["duration_sec"] for item in shots], lengths)
        self.assertTrue(all("白色围巾" in shot["prompt"] for shot in shots))
        self.assertEqual(self.api.post(path, json=body).json(), record)
        self.assertEqual(len(self.remote.writes), 1)
        self.assertEqual(self.api.post("/api/story/review", json=self.board).status_code, 200)
        self.assertEqual(self.api.post("/api/story/review", json=dict(self.board, long_story=True)).status_code, 422)
        self.assertEqual(self.api.post("/api/story/generate",
            json=dict(seconds=4, count=2, segments=self.shots)).status_code, 400)
        self.assertFalse(self.remote.posts or s._jobs)

    def test_rc6_story_draft_digest_stays_compatible(self):
        old = dict(digest="d076e6b8a3dd688a051b60dd3e814c81b3730a132eb2305280e27d1444c2b947",
                   status="done", result={"story_title":"船与河"})
        s._put_draft(s._draft_file(self.key), old)
        req = dict(mode="story", outline="船与河", count=3, seconds=5,
                   cues=["", "桥", ""], durations=[5,12,7])
        path = "/api/drafts/"+self.key
        self.assertEqual(self.api.post(path, json=req).json(), old)
        self.assertEqual(self.api.post(path, json=dict(req, long_story=False)).json(), old)
        self.assertFalse(self.remote.writes or self.remote.posts)

    def test_minute_example_is_local_and_retake_only_submits_the_last_shot(self):
        example = Path(__file__).resolve().parents[1]/"static"/"river-minute.json"
        board = main.read_board(example)
        self.assertEqual(self.api.post("/api/story/review", json=board).json(), board)
        shots = board["segments"]
        self.assertEqual([s["duration_sec"] for s in shots], [10]*6)
        self.assertFalse(board["ref_images"] or board["cast_id"])
        for prev, current in zip(shots, shots[1:]):
            self.assertEqual(prev["ending"], current["opening"])
            self.assertIn("Opening composition: "+prev["ending"], current["prompt"])
        self.assertFalse(self.remote.writes or self.remote.posts or s._jobs)
        self.remote.clips = [sample(self.root/"sample.mp4", "blue")]
        path = "/api/story/generate"
        body = dict(outline=board["outline"], count=6, seconds=10, cues=board["cues"], segments=shots,
                    request_id=self.key, long_story=True, transition="auto")
        with patch.object(video, "supports_motion", return_value=True):
            self.assertEqual(self.api.post(path, json=body).status_code, 200)
            original = self.wait_job(self.key, "done")
            key = "6"*32
            revise = dict(body, request_id=key, source_job_id=self.key, reuse_count=5)
            self.assertEqual(self.api.post(path, json=dict(revise, long_story=False)).status_code, 400)
            self.assertEqual(len(self.remote.posts), 6)
            self.assertEqual(self.api.post(path, json=revise).status_code, 200)
            done = self.wait_job(key, "done")
        self.assertEqual(done["segment_paths"][:5], original["segment_paths"][:5])
        self.assertNotEqual(done["segment_paths"][-1], original["segment_paths"][-1])
        self.assertEqual(done["links"][-1], "frame")
        self.assertEqual(len(self.remote.posts), 7)
        self.assertFalse(self.remote.writes)

    def test_overlong_edits_are_checked_again_and_keep_the_same_job_id_available(self):
        key = "8"*32
        shots = [dict(z) for z in self.shots]
        shots[-1].update(duration_sec=11, prompt="最后一段延长")
        self.assertEqual(self.api.post("/api/story/review", json=dict(self.board, segments=shots)).status_code, 400)
        payload = dict(self.story, request_id=key, segments=shots, auto_plan=False)
        self.assertEqual(self.api.post("/api/story/generate", json=payload).status_code, 400)
        self.assertNotIn(key, s._jobs)
        self.assertFalse(self.remote.posts or self.remote.writes)
        payload["segments"][-1].update(duration_sec=10, prompt="最后一段缩短")
        self.remote.clips = [sample(self.root/"sample.mp4", "green")]
        self.assertEqual(self.api.post("/api/story/generate", json=payload).status_code, 200)
        done = self.wait_job(key, "done")
        self.assertIn("最后一段缩短", done["plans"][-1]["script"])
        self.assertEqual(len(self.remote.posts), 6)

    def test_six_shots_timeout_on_fifth_then_resume_without_reposting(self):
        self.remote.clips = [sample(self.root/"test.mp4", "blue", True)]
        path = "/api/story/generate"
        req = dict(self.story, auto_plan=True, request_id=self.key, transition="auto")
        original = video.ComfyUIClient._get_history
        self.swap(config, "POLL_TIMEOUT_SEC", .12)

        def interrupted(client, pid):
            if pid == "pid-5":
                return {}
            return original(client, pid)

        with patch.object(video, "supports_motion", return_value=True), \
             patch.object(video.ComfyUIClient, "_get_history", interrupted):
            self.assertEqual(self.api.post(path, json=req).status_code, 200)
            paused = self.wait_job(self.key, "paused")
        self.assertEqual(paused["prompt_id"], "pid-5")
        self.assertEqual(len(paused["clips"]), 4)
        s._jobs.clear()
        s._restore_jobs()
        self.assertEqual(self.api.post(path, json=req).json()["status"], "paused")
        self.assertEqual(self.api.post(path, json=dict(req, long_story=False)).status_code, 409)
        self.assertEqual(len(self.remote.posts), 5)
        self.assertEqual(self.api.post("/api/generate/"+self.key+"/resume", json={}).status_code, 200)
        result = self.wait_job(self.key, "done")
        self.assertTrue(result["long_story"])
        self.assertEqual(result["links"], ["cut"]+["motion"]*5)
        self.assertEqual(result["prompt_ids"], [f"pid-{i}" for i in range(1, 7)])
        self.assertEqual(self.api.post(path, json=req).json()["status"], "done")
        self.assertEqual([video.media_inputs(x["prompt"])["seconds"] for x in self.remote.posts], [10]*6)
        self.assertEqual(len(self.remote.writes), 1)

    def test_cli_uniform_mixed_board_and_unchanged_default(self):
        base = ["小船", "--story", "6", "--write-only"]
        with redirect_stderr(io.StringIO()):
            for args in (base+["--seconds","10"], base+["--durations","10,10,10,10,10,10"],
                         base+["--long-story","--durations","10,10,10,10,10,11"],
                         ["单片","--write-only","--long-story"]):
                with self.assertRaises(SystemExit):
                    main.arguments(args)
            for flags in (["--durations","8,10,12,8,12,10"], ["--seconds","10"]):
                args = main.arguments(base+["--long-story"]+flags)
                with patch.object(main,"request",side_effect=[{"characters":[]},{"status":"done"}]) as send:
                    main.execute(args, None)
                self.assertTrue(send.call_args.args[2]["long_story"])

            def call(method, url, json, **kwargs):
                return self.api.request(method, urlsplit(url).path, json=json)

            client = SimpleNamespace(request=call)
            path = self.root/"一分钟.json"
            path.write_text(json.dumps(self.board), encoding="utf8")
            flags = ["--board", str(path)]
            self.assertEqual(len(main.execute(main.arguments(flags),client)["segments"]), 6)
            with self.assertRaises(ValueError):
                main.execute(main.arguments(flags+["--generate"]), client)
            self.assertFalse(self.remote.posts or self.remote.writes or s._jobs)
            self.remote.clips = [sample(self.root/"red.mp4", "red")]
            args = main.arguments(flags+["--generate","--long-story","--request-id",self.key])
            main.execute(args, client)
            job = self.wait_job(self.key, "done")
        self.assertTrue(job["long_story"])
        self.assertFalse(self.remote.writes)
        self.assertEqual(len(self.remote.posts), 6)
