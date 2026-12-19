"""Portable storyboards are local text, with no executable task state."""
from copy import deepcopy

from tests.support import Isolated, s, cast, planner, film, requests, FakeRemote, sample, character_lib


def example(refs):
    entries, _ = cast.prepare(refs)
    subject = cast.definitions(entries)
    draft = planner._render(film(3),subject,5,"9:16")
    return dict(format="tiansuluo.story.v1",story_title="阿圆与小船",outline="阿圆看着小船漂过三座桥",
                aspect_ratio="9:16",cues=["", "小船穿过第二座桥",""],ref_images=refs,
                cast_id=cast.fingerprint(entries) if entries else "",segments=draft["segments"])


class Storyboards(Isolated):
    url = "/api/story/review"

    def setUp(self):
        super().setUp()
        self.board = example([self.actor()])

    def test_reload_is_local_and_retains_shot_edits(self):
        self.board["segments"][1]["cut"] = True
        self.board["segments"][1]["prompt"] = "小船向前，纸张留在船里。"
        first = self.api.post(self.url,json=self.board)
        self.assertEqual(first.status_code,200,first.text[:160])
        board = first.json()
        again = self.api.post(self.url,json=board)
        self.assertEqual(again.json(),board)
        self.assertTrue(board["segments"][1]["cut"])
        self.assertEqual(board["cues"],self.board["cues"])
        self.assertIn("小船向前",board["segments"][1]["prompt"])
        self.assertIn("绿色纸球",board["segments"][1]["prompt"])
        self.assertNotIn(str(self.root),first.text)
        self.assertFalse(s._jobs)
        requests.Session.request.assert_not_called()

    def test_rejects_untrusted_job_state_and_malformed_data(self):
        for extra in ({"request_id":"b"*32},{"auto_plan":True},{"workflow_path":"other.json"},
                      {"source_job_id":"b"*32},{"shutdown_after":False},{"format":"v0"}):
            result = self.api.post(self.url,json={**self.board,**extra})
            self.assertEqual(result.status_code,422)
        for change in ({"id":2},{"duration_sec":6},{"prompt":"  "},{"prompt":"<Picture 12>"},
                       {"id":True},{"duration_sec":3},{"cut":"1"},{"name":"ignore"}):
            data=deepcopy(self.board)
            data["segments"][0].update(change)
            self.assertIn(self.api.post(self.url,json=data).status_code,(400,422))
        self.assertFalse(s._jobs)
        requests.Session.request.assert_not_called()

    def test_rejects_unavailable_or_changed_reference(self):
        board=deepcopy(self.board)
        board["ref_images"][0]["image"]="../foreign.png"
        self.assertEqual(self.api.post(self.url,json=board).status_code,400)
        character_lib.update_character("阿圆",description="全新的角色造型")
        self.assertEqual(self.api.post(self.url,json=self.board).status_code,400)
        self.assertFalse(s._jobs)
        requests.Session.request.assert_not_called()

    def test_loaded_story_needs_no_second_writer(self):
        review=self.api.post(self.url,json=self.board).json()
        remote=FakeRemote([sample(self.root/"card.mp4","orange")])
        self.swap(requests.Session,"request",remote.request)
        key="d"*32
        body={k:v for k,v in review.items() if k!="format"}
        body.update(auto_plan=False,request_id=key,count=3,seconds=5,transition="auto")
        self.assertEqual(self.api.post("/api/story/generate",json=body).status_code,200)
        done=self.wait_job(key,"done")
        self.assertEqual(done["media"]["frames"],36)
        self.assertEqual(done["display_title"],self.board["story_title"])
        self.assertEqual(self.api.get("/api/jobs").json()["jobs"][0]["title"],self.board["story_title"])
        self.assertFalse(remote.writes)
        self.assertEqual(len(remote.posts),3)
