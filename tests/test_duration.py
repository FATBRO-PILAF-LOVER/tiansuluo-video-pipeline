"""Check chosen seconds all the way from a draft to the submitted workflow."""
import io
import json
import time
from contextlib import redirect_stderr
from unittest.mock import patch

from tests.support import Isolated, FakeRemote, requests, sample, video, planner, s, film
from tests.test_storyboard import example
import main
import writer


class DurationTests(Isolated):
    def setUp(self):
        super().setUp()
        self.provider = FakeRemote([], 3)
        self.swap(requests.Session, "request", self.provider.request)
        self.ref = self.actor()
        self.req = dict(outline="阿圆看一艘红纸船从桥下漂过", count=3, durations=[5, 12, 7],
                        cues=["纸船漂近", "缓缓穿过", "远去"], ref_images=[self.ref])
        self.key = "a"*32

    def assert_shots(self, shots, durations):
        self.assertEqual([s["duration_sec"] for s in shots], durations)
        for item, n in zip(shots, durations):
            self.assertIn(f"Create a {n}-second", item["prompt"])
            self.assertIn("白色围巾", item["prompt"])

    def test_individual_durations_from_writer_to_reopen(self):
        path = "/api/drafts/" + self.key
        payload = dict(self.req, mode="story")
        self.assertEqual(self.api.post(path, json=payload).status_code, 200)
        for _ in range(100):
            record = self.api.get(path).json()
            if record["status"] != "writing":
                break
            time.sleep(.02)
        self.assertEqual(record["status"], "done", record.get("message"))
        self.assertEqual(self.api.post(path, json=payload).json(), record)
        self.assertEqual(self.api.post(path, json=dict(payload,durations=[5,7,12])).status_code,409)
        shots = record["result"]["segments"]
        self.assert_shots(shots, [5,12,7])
        self.assertEqual(len(self.provider.writes), 1)
        user = json.loads(self.provider.writes[0]["json"]["messages"][-1]["content"])
        self.assertIn("clip 2: 12s", user["delivery"])
        board = example([self.ref])
        board["segments"] = shots
        saved = self.api.post("/api/story/review", json=board)
        self.assertEqual(saved.status_code,200)
        self.assert_shots(saved.json()["segments"], [5,12,7])
        self.assertFalse(self.provider.posts)

    def test_mixed_one_click_graph_and_receipts(self):
        self.provider.clips = [sample(self.root / "clip.mp4", "green")]
        url = "/api/story/generate"
        req = dict(self.req,auto_plan=True,request_id=self.key,transition="auto")
        with patch.object(video,"supports_motion",return_value=True):
            self.assertEqual(self.api.post(url,json=req).status_code,200)
            result = self.wait_job(self.key, "done")
        self.assert_shots(result["story"]["segments"], [5,12,7])
        self.assertEqual(result["links"], ["cut","motion","motion"])
        self.assertEqual([p["duration_sec"] for p in result["plans"]], [5,12,7])
        graphs = [p["prompt"] for p in self.provider.posts]
        self.assertEqual([video.media_inputs(w)["seconds"] for w in graphs], [5,12,7])
        for duration, graph in zip([12,7], graphs[1:]):
            node = next(x for x in graph.values() if x["class_type"]=="MiniMaxH3ReferenceToVideo")
            self.assertLessEqual(abs(node["inputs"]["length"]-22-duration*24), 8.5)
        self.assertEqual(self.api.post(url, json=req).json()["status"], "done")
        self.assertEqual(len(self.provider.posts), 3)
        self.assertEqual(len(self.provider.writes), 1)
        # Fixture clips are deliberately much shorter than requested seconds.
        self.assertEqual(result["chapter_starts"], [0,.5,1])

    def test_single_raw_uses_selected_length_not_template_default(self):
        self.provider.clips = [sample(self.root / "blue.mp4","blue")]
        req = dict(request_id=self.key, theme="红船", script="一只小船经过", duration_sec=15)
        self.assertEqual(self.api.post("/api/generate", json=req).status_code, 200)
        self.wait_job(self.key,"done")
        self.assertEqual(video.media_inputs(self.provider.posts[0]["prompt"])["seconds"],15)
        self.assertFalse(self.provider.writes)

    def test_invalid_durations_cannot_reach_writer_or_gpu(self):
        for durations in ([5,12], [10,20,21], [24,24,4], [4,0,6], [25,5,7], ["5",12,7], [True,7,7]):
            payload = dict(self.req,durations=durations)
            for url, extra in (("/api/drafts/"+self.key, {"mode":"story"}),
                               ("/api/story/optimize",{}), ("/api/story/generate",{"auto_plan":True})):
                self.assertIn(self.api.post(url,json={**payload,**extra}).status_code,(400,422))
        shots = example([self.ref])["segments"]
        self.assertEqual(self.api.post("/api/story/generate",json=dict(self.req,segments=shots)).status_code,400)
        self.assertEqual(self.api.post("/api/generate",json={"theme":"a","script":shots[0]["prompt"],
                         "ref_images":[self.ref],"duration_sec":10}).status_code,400)
        self.assertFalse(self.provider.posts or self.provider.writes or s._jobs)
        self.assertFalse(s._draft_file(self.key).exists())

    def test_remote_seconds_limit_checked_before_any_clip(self):
        self.provider.clips = [sample(self.root / "yellow.mp4","yellow")]
        original = self.provider.request
        def capped(method,url,**kwargs):
            r = original(method,url,**kwargs)
            if url.endswith("ZealmanH3PickReferenceMedia"):
                fields = r.json()["ZealmanH3PickReferenceMedia"]["input"]["required"]
                fields["seconds"] = ["INT", {"min":1,"max":10}]
            return r
        self.swap(requests.Session, "request", staticmethod(capped))
        payload = dict(self.req,auto_plan=True, request_id=self.key,transition="cut")
        self.api.post("/api/story/generate",json=payload)
        result = self.wait_job(self.key,"failed")
        self.assertIn("12 秒",result["message"])
        self.assertFalse(self.provider.posts or self.provider.uploads)

    def test_cli_mixed_timing(self):
        with redirect_stderr(io.StringIO()):
            base = ["过桥", "--story", "3", "--write-only", "--durations"]
            args = main.arguments([*base,"5,12,7"])
            with patch.object(main,"request",side_effect=[{"characters":[]},{"status":"done"}]) as send:
                main.execute(args,None)
            self.assertEqual(send.call_args.args[2]["durations"], [5,12,7])
            for fields in [["4,5"],["24,24,4"],["5,6,1"],["5,6.5,7"],["5,12,7","--seconds","5"]]:
                with self.assertRaises(SystemExit):
                    main.arguments([*base,*fields])

    def test_compact_local_single_preserves_character_and_timing(self):
        result = dict(film(1)["segments"][0],setting="bank",start_frame="standing")
        with patch.object(writer,"provider",return_value="local"), \
                patch.object(writer,"complete",return_value=json.dumps(result)) as call:
            reply=self.api.post("/api/optimize",json={"theme":"小船过桥","duration_sec":18,"ref_images":[self.ref]})
        self.assertEqual(reply.status_code,200)
        script=reply.json()["script"]
        self.assertIn("Create a 18-second",script)
        self.assertIn("白色围巾",script)
        self.assertIn("<Picture 1>",script)
        self.assertNotIn("segments",call.call_args.kwargs["schema"]["properties"])
        self.assertEqual(call.call_count,1)
        for raw in ["{}", "[]", "bad", json.dumps(dict(result,action=""))]:
            with self.assertRaises(ValueError):
                planner._single_plan(raw)
