"""Hosted H3 protocol tests. No paid service, user credentials or uploads."""
import base64
import json
import os
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace
import socket
from urllib.parse import urlsplit, parse_qs

from tests.support import Isolated, config, film, media, planner, requests, s, sample, video
import hosted_h3 as h
import temp_media
import main


class Reply:
    def __init__(self, data=None, content=b"", status=200):
        self.data = data
        self.status_code = status
        self.content = content
        self.headers = {"Content-Length":str(len(content))}

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def json(self):
        return {"code":"Success", "data":self.data}

    def iter_content(self, chunk):
        yield self.content


class Hosted(Isolated):
    def setUp(self):
        super().setUp()
        sample(self.root/"shot.mp4", "blue", True)
        self.binary = (self.root/"shot.mp4").read_bytes()
        self.key = "e"*32
        self.payload = dict(video_backend="hosted", duration_sec=6, theme="散步", script="雨后散步",
                            request_id=self.key)
        self.posts, self.reads, self.downloads = [], [], []
        self.fault = ""
        self.marker = "only-present-in-signature"
        self.image = "https://images.example.org/1.png?sign="+self.marker
        self.url = "https://media.example.org/file.mp4?sign="+self.marker
        env = patch.dict(os.environ, TSSL_HOSTED_TOKEN="fake-hosted", TSSL_HOSTED_MAX_YUAN="3")
        env.start()
        self.addCleanup(env.stop)
        self.swap(requests.Session, "request", self.network)
        self.swap(socket, "getaddrinfo", lambda *a,**kw:[(0,0,0,"",("8.8.8.8",443))])
        for obj, key in [(s,"_select"), (s,"_shutdown_after"), (video,"load_workflow_template"),
                         (s.watchdog,"job_started"), (s.watchdog,"job_finished")]:
            self.swap(obj, key, self.forbidden)
        self.swap(config, "COMFYUI_BASE_URL", "")

    def forbidden(self, *args, **kwargs):
        self.fail("hosted generation must not use instances or the local template")

    def network(self, method, url, **kw):
        self.assertIs(kw.get("allow_redirects"), False)
        if url == self.url:
            self.downloads.append(url)
            self.assertNotIn("Authorization", kw.get("headers",{}))
            return Reply(content=b"truncated" if self.fault=="corrupt" else self.binary)
        self.assertTrue(url.startswith(h.ROOT+"/"),url)
        self.assertEqual(kw["headers"]["Authorization"], "fake-hosted")
        if method == "POST":
            self.posts.append((url.split("/")[-1],kw["json"]))
            if self.fault=="lost":
                raise requests.Timeout(self.marker)
            if self.fault=="rejected":
                return Reply(status=403)
            return Reply({"task_id":f"remote-{len(self.posts):02d}"})
        self.assertEqual(method, "GET")
        task = url.split("/")[-1]
        self.reads.append(task)
        if self.fault=="timeout":
            raise requests.Timeout(self.marker)
        if self.fault=="wrong":
            task = "wrong-id"
        if self.fault=="busy" or (self.fault=="second" and task=="remote-02"):
            return Reply({"task_id":task,"status":"QUEUED"})
        return Reply({"task_id":task, "status":"completed" if len(self.posts)%2 else "SUCCESS",
                      "results":[{"type":"video","url":self.url}]})

    def run_one(self, status="done", **args):
        r = self.api.post("/api/hosted/generate",json={**self.payload,**args})
        self.assertEqual(r.status_code,200,r.text)
        return self.wait_job(self.key,status)

    def story(self, n=3, **changes):
        data = dict(video_backend="hosted", request_id=self.key,
                    segments=planner._render(film(n),[],5,"9:16")["segments"],
                    outline="小船过桥", transition="auto")
        return self.api.post("/api/hosted/story/generate", json={**data,**changes})

    def resume(self, **changes):
        return self.api.post(f"/api/generate/{self.key}/resume",json=changes)

    def reload(self):
        s._jobs.clear()
        s._restore_jobs()

    def test_preview_no_billing_and_manual_ref_private(self):
        ref = self.actor()
        data = dict(ref_images=[ref],hosted_urls=[self.image])
        self.assertEqual(self.api.post("/api/prompt/preview",json={**self.payload,**data}).status_code,200)
        self.assertFalse(self.posts)
        result = self.run_one(**data)
        self.assertEqual(result["hosted_quote"]["high_fen"],30)
        self.assertEqual(len(self.posts),1)
        which, payload = self.posts[0]
        self.assertEqual((which,payload["ref_image_0"],payload["resolution"]),(h.U24,self.image,"768p竖"))
        self.assertIn("白色围巾",payload["prompt"])
        self.assertIn("<Picture 1>",payload["prompt"])
        self.assertNotIn("hosted_urls",result)
        for info in (s._checkpoint(self.key).read_text("utf8"), json.dumps(result),
                     self.api.get("/api/jobs").text, self.api.get("/api/capabilities").text):
            self.assertNotIn(self.marker,info)
            self.assertNotIn("fake-hosted",info)
        self.assertEqual(self.run_one(**data)["status"],"done")
        self.assertEqual(len(self.posts),1)

    def test_reload_only_hosted_settings_no_echo_or_network(self):
        settings = self.root/"private.env"
        self.swap(config, "ENV_FILE", str(settings))
        self.swap(config, "HOSTED_ENV_KEYS", {"TSSL_HOSTED_MAX_YUAN"})
        self.swap(h, "_file_values", {})
        settings.write_text(f"TSSL_HOSTED_TOKEN={self.marker}\nTSSL_HOSTED_MAX_YUAN=50\nTSSL_WRITER=other", "utf-8-sig")
        before = dict(os.environ)
        response = self.api.post("/api/hosted/reload", json={})
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["configured"])
        self.assertEqual(response.json()["limit_fen"], 300)
        self.assertNotIn(self.marker, response.text)
        self.assertEqual(h._env("TOKEN"), self.marker)
        self.assertEqual(before, dict(os.environ))
        settings.write_bytes(b"\xff")
        self.assertEqual(self.api.post("/api/hosted/reload").status_code, 400)
        self.assertEqual(h._env("TOKEN"), self.marker)
        settings.write_text("", "utf8")
        self.assertFalse(self.api.post("/api/hosted/reload").json()["configured"])
        self.assertFalse(self.posts or self.reads or self.downloads)

    def test_no_config_change_while_generating(self):
        s._jobs[self.key] = dict(status="generating", request={"video_backend":"hosted_s3"})
        with patch.object(h, "reload_settings", side_effect=self.forbidden):
            self.assertEqual(self.api.post("/api/hosted/reload").status_code, 409)

    def test_limits_bad_url_and_routing(self):
        ref = self.actor()
        for change in [dict(duration_sec=16),dict(duration_sec=None),dict(quality="high"),
                       dict(ref_images=[ref]), dict(shutdown_after=True),dict(video_backend="classic"),
                       dict(ref_images=[ref],video_backend="hosted_s3"),
                       dict(ref_images=[ref],hosted_urls=["https://127.0.0.1/p.png"]),
                       dict(ref_images=[ref],hosted_urls=["http://public.test/a.png"]),
                       dict(ref_images=[ref],hosted_urls=[self.image],quality="high",aspect_ratio="1:1")]:
            self.assertEqual(self.api.post("/api/hosted/generate",json={**self.payload,**change}).status_code,400)
        self.assertEqual(self.api.post("/api/generate",json=self.payload).status_code,400)
        self.assertEqual(self.story(transition="motion").status_code,400)
        self.assertEqual(self.story(transition="frame").status_code,400)
        for value in ("0","NaN","-1","1.234","0.29"):
            os.environ["TSSL_HOSTED_MAX_YUAN"]=value
            self.assertEqual(self.api.post("/api/hosted/generate",json=self.payload).status_code,400)
        os.environ["TSSL_HOSTED_MAX_YUAN"]="3"
        os.environ.pop("TSSL_HOSTED_TOKEN")
        self.swap(s.ac,"TOKEN","fake-manager")
        self.assertEqual(self.api.post("/api/hosted/generate",json=self.payload).status_code,400)
        self.assertFalse(self.posts)
        self.assertFalse(s._jobs)

    def test_detail_preserves_index_and_quote(self):
        ref = self.actor()
        for args in ({}, {"ref_images":[ref],"hosted_urls":[self.image],"aspect_ratio":"1:1"}):
            r = self.api.post("/api/hosted/generate",json={**self.payload,"quality":"detail",**args})
            self.assertEqual(r.status_code,400)
        done=self.run_one(ref_images=[ref],hosted_urls=[self.image],quality="detail",duration_sec=15)
        w, body = self.posts[0]
        self.assertEqual((w,body["mode"],body["resolution"]), (h.DETAIL,"高质模式","1088p竖(1088*1920)"))
        q=done["hosted_quote"]
        self.assertEqual((q["low_fen"],q["high_fen"]),(75,90))

    def test_2k_landscape(self):
        self.run_one(ref_images=[self.actor()],hosted_urls=[self.image],quality="high",aspect_ratio="16:9")
        self.assertEqual(self.posts[0][0],h.TWO_K)
        self.assertEqual(self.posts[0][1]["resolution"],"1440p横")

    def test_text_and_cli(self):
        args = main.arguments(["散步","--raw","--generate","--request-id",self.key,
                               "--video-backend","hosted","--quality","draft","--ratio","1:1"])
        def call(method, url, json, **kwargs):
            return self.api.request(method, urlsplit(url).path, json=json)
        self.assertEqual(main.execute(args,SimpleNamespace(request=call))["job_id"],self.key)
        job = self.wait_job(self.key,"done")
        self.assertEqual(job["workflow_id"],h.TEXT)
        self.assertEqual(self.posts[0][1]["resolution"],"480p(1:1)")
        self.assertNotIn("ref_image_0",self.posts[0][1])
        self.assertFalse(job["shutdown_after"])

    def test_timed_out_middle_segment_reconnect_and_retake(self):
        self.swap(config,"POLL_TIMEOUT_SEC",.02)
        self.fault="second"
        self.assertEqual(self.story().status_code,200)
        paused=self.wait_job(self.key,"paused")
        self.assertEqual(paused["prompt_id"],"remote-02")
        self.assertEqual(len(self.posts),2)
        self.reload()
        self.fault=""
        self.assertEqual(self.resume().status_code,200)
        done=self.wait_job(self.key,"done")
        self.assertEqual(len(self.posts),3)
        self.assertEqual(done["links"],["cut"]*3)
        self.assertEqual(done["media"]["frames"],36)
        self.assertEqual(len(done["chapter_starts"]),3)
        self.assertEqual(self.story(source_job_id=self.key,reuse_count=2,request_id="b"*32).status_code,200)
        new=self.wait_job("b"*32,"done")
        self.assertEqual(len(self.posts),4)
        self.assertEqual(new["segment_paths"][:2],done["segment_paths"][:2])
        self.assertEqual(new["hosted_quote"]["high_fen"],25)

    def test_unknown_receipt_requires_matching_number_never_resubmits(self):
        self.fault="lost"
        unknown=self.run_one("unknown")
        self.assertNotIn(self.marker,unknown["message"])
        self.assertIn("等待响应超时", unknown["message"])
        self.assertGreaterEqual(unknown["submit_started_at"], unknown["started_at"])
        self.assertFalse(unknown["can_retry_start"])
        self.reload()
        self.assertEqual(self.resume().status_code,409)
        self.fault="wrong"
        self.assertEqual(self.resume(task_id="remote-01").status_code,409)
        self.fault=""
        self.assertEqual(self.resume(task_id="remote-01").status_code,200)
        self.wait_job(self.key,"done")
        self.assertEqual(len(self.posts),1)

    def test_retrieve_only_then_relink_without_reposting(self):
        self.swap(config, "POLL_TIMEOUT_SEC", .02)
        self.fault = "second"
        self.assertEqual(self.story(ref_images=[self.actor()], hosted_urls=[self.image]).status_code, 200)
        self.wait_job(self.key, "paused")
        self.reload()
        self.fault = ""
        with patch.dict(os.environ, TSSL_HOSTED_MAX_YUAN="0"):
            self.assertEqual(self.resume(retrieve_only=True).status_code, 200)
            job = self.wait_job(self.key, "paused")
            self.assertEqual(len(job["segment_paths"]), 2)
            self.assertIsNone(job["prompt_id"])
            self.assertEqual(self.resume(retrieve_only=True).status_code, 409)
        self.assertEqual(len(self.posts), 2)
        self.reload()
        self.assertEqual(self.resume().status_code, 200)
        self.wait_job(self.key, "paused")
        self.assertEqual(len(self.posts), 2)
        self.assertEqual(self.resume(hosted_urls=[self.image+"-new"]).status_code, 200)
        self.wait_job(self.key, "done")
        self.assertEqual(len(self.posts), 3)
        self.assertEqual(self.posts[-1][1]["ref_image_0"], self.image+"-new")
        self.assertNotIn(self.marker, s._checkpoint(self.key).read_text("utf8"))

    def test_unknown_retrieval_stops_before_new_submit(self):
        self.fault = "lost"
        self.assertEqual(self.story(n=2).status_code, 200)
        self.wait_job(self.key, "unknown")
        self.reload()
        self.fault = ""
        self.assertEqual(self.resume(task_id="remote-01", retrieve_only=True).status_code, 200)
        job = self.wait_job(self.key, "paused")
        self.assertEqual(len(job["segment_paths"]), 1)
        self.assertEqual(len(self.posts), 1)

    def test_receipt_write_failure_is_recoverable(self):
        save = s.save_json
        def fail_after_receipt(path, record):
            if record.get("prompt_id"):
                raise OSError("disk full")
            return save(path, record)
        with patch.object(s, "save_json", fail_after_receipt):
            job = self.run_one("paused")
            self.assertTrue(job["storage_error"])
            self.assertEqual(job["prompt_id"], "remote-01")
            self.assertEqual(self.resume().status_code, 507)
        self.assertEqual(self.resume().status_code, 200)
        self.wait_job(self.key, "done")
        self.assertEqual(len(self.posts), 1)

    def test_read_outage_then_partial_file(self):
        self.fault="timeout"
        self.run_one("paused")
        self.assertEqual(self.reads,["remote-01"]*3)
        self.fault="corrupt"
        self.assertEqual(self.resume().status_code,200)
        self.wait_job(self.key,"paused")
        self.assertFalse(list(Path(config.OUTPUTS_DIR).iterdir()))
        self.fault=""
        self.assertEqual(self.resume().status_code,200)
        self.wait_job(self.key,"done")
        self.assertEqual(len(self.posts),1)

    def test_reject_no_instance_retry(self):
        self.fault="rejected"
        self.assertFalse(self.run_one("failed")["can_retry_start"])
        self.assertEqual(self.api.post(f"/api/generate/{self.key}/retry-start").status_code,409)
        self.assertEqual(len(self.posts),1)

    def test_diagnostics_do_not_expose_provider_response_or_retry(self):
        cases = [
            (Reply(status=502), "HTTP 502"), (Reply(status=307), "HTTP 307"),
            (Reply(), "平台未返回标准成功回执"), (Reply({}), "缺少有效任务号"),
            (requests.exceptions.SSLError(self.marker), "HTTPS"),
            (requests.ConnectionError(self.marker), "网络连接中断"),
            (requests.ConnectTimeout(self.marker), "连接超时"),
        ]
        for msg, expected in (("invalid ref_image_0", "图片格式"), ("余额不足", "余额"),
                              ("invalid token", "令牌"), ("rate limit", "频繁"), ("参数", "参数")):
            reply = Reply()
            reply.json = lambda msg=msg: {"code":"Fail","msg":msg+" "+self.image+" fake-hosted"}
            cases.append((reply, expected))
        invalid = Reply()
        invalid.json = lambda: json.loads(self.marker)
        cases.append((invalid, "有效 JSON"))
        for result, expected in cases:
            with self.subTest(expected=expected), patch.object(requests.Session,"request",side_effect=[result]) as send:
                with self.assertRaises(video.SubmissionUnknown) as err:
                    h.submit(h.U24,{})
                send.assert_called_once()
                self.assertIn(expected,str(err.exception))
                self.assertNotIn(self.marker,str(err.exception))
                self.assertNotIn("fake-hosted",str(err.exception))
        for status in (400,401,402,403,413,422,429):
            with patch.object(requests.Session,"request",return_value=Reply(status=status)) as send:
                with self.assertRaisesRegex(video.GenerationFailed, f"HTTP {status}"):
                    h.submit(h.U24,{})
                send.assert_called_once()

    def local_images(self):
        ref = self.actor()
        pose = Path(config.CHARACTER_LIB_DIR)/ref["folder"]/ref["image"]
        pose.write_bytes(Path(media.end_frame(str(self.root/"shot.mp4"))).read_bytes())
        sample(self.root/"red.mp4","red")
        scene = Path(config.UPLOAD_DIR)/"scene.png"
        scene.write_bytes(Path(media.end_frame(str(self.root/"red.mp4"))).read_bytes())
        return [ref, {"image":scene.name,"kind":"env"}], [pose,scene]

    def test_direct_two_images_never_go_to_storage_or_checkpoint(self):
        self.swap(s, "TemporaryMedia", self.forbidden)
        self.swap(h, "PrivateMedia", self.forbidden)
        refs, files = self.local_images()
        args = dict(ref_images=refs, video_backend="hosted_direct",duration_sec=15)
        self.assertTrue(self.api.get("/api/capabilities").json()["hosted"]["inline"])
        preview=self.api.post("/api/prompt/preview",json={**self.payload,**args})
        self.assertEqual(preview.status_code,200,preview.text)
        self.assertFalse(self.posts)
        done=self.run_one(**args)
        self.assertEqual((done["hosted_quote"]["low_fen"],done["hosted_quote"]["high_fen"]),(60,75))
        self.assertEqual(len(self.posts),1)
        workflow, body=self.posts[0]
        self.assertEqual((workflow,body["duration"],body["resolution"]),(h.U24,15,"768p竖"))
        self.assertIn("<Picture 1>",body["prompt"])
        self.assertIn("<Picture 2>",body["prompt"])
        sent=json.loads(json.dumps(body))
        for index,path in enumerate(files):
            prefix, value=sent[f"ref_image_{index}"].split(",",1)
            self.assertEqual(prefix,"data:image/png;base64")
            self.assertEqual(base64.b64decode(value,validate=True),temp_media.clean_png(path))
            for text in (s._checkpoint(self.key).read_text("utf8"),json.dumps(done),
                         self.api.get("/api/jobs").text,repr(body)):
                self.assertNotIn(value,text)
        self.reload()
        self.run_one(**args)
        self.assertEqual(len(self.posts),1)

    def test_local_image_check_no_token_no_writes_no_cloud(self):
        refs, files=self.local_images()
        self.swap(requests.Session,"request",self.forbidden)
        self.swap(s,"TemporaryMedia",self.forbidden)
        self.swap(h,"PrivateMedia",self.forbidden)
        os.environ.pop("TSSL_HOSTED_TOKEN")
        args=dict(video_backend="hosted_direct",ref_images=refs)
        route="/api/hosted/check-images"
        r=self.api.post(route,json=args)
        self.assertEqual(r.status_code,200,r.text)
        size=sum(len(temp_media.DirectMedia().stage(path)) for path in files)
        self.assertEqual(r.json(),{"count":2,"inline_bytes":size,"limit_bytes":h.MAX_INLINE_BYTES})
        for change in ({"ref_images":[]},{"video_backend":"hosted_temp"},{"cast_id":"stale"},{"hosted_urls":[self.image]}):
            r=self.api.post(route,json={**args,**change})
            self.assertEqual(r.status_code,400)
            self.assertNotIn(self.marker,r.text)
        files[0].write_bytes(b"not a png")
        self.assertEqual(self.api.post(route,json=args).status_code,400)
        self.assertFalse(s._jobs or list(Path(config.LOGS_DIR).glob("job_*")))

    def test_direct_story_reconnect_persists_only_task_ids_and_reuses_tail_frame(self):
        refs,_ = self.local_images()
        self.fault="second"
        self.swap(config, "POLL_TIMEOUT_SEC",.03)
        response = self.story(ref_images=refs[:1],video_backend="hosted_direct")
        self.assertEqual(response.status_code,200,response.text)
        job=self.wait_job(self.key,"paused")
        self.assertEqual(job["prompt_id"],"remote-02")
        self.assertEqual(len(self.posts),2)
        self.assertNotIn("base64",s._checkpoint(self.key).read_text("utf8"))
        self.reload()
        self.fault=""
        self.assertEqual(self.resume().status_code,200)
        job=self.wait_job(self.key,"done")
        self.assertEqual(job["links"],["cut","frame","frame"])
        self.assertEqual(job["prompt_ids"],["remote-01","remote-02","remote-03"])
        self.assertEqual(len(self.posts),3)
        self.assertNotIn("ref_image_1",self.posts[0][1])
        for _,body in self.posts[1:]:
            self.assertEqual(body["ref_image_0"],self.posts[0][1]["ref_image_0"])
            self.assertTrue(body["ref_image_1"].startswith("data:image/png;base64,"))
            self.assertIn("<Picture 2>",body["prompt"])
        self.assertEqual(job["media"]["frames"],36)

    def test_direct_upload_stops_locally_on_invalid_input_or_size(self):
        refs, files = self.local_images()
        for changes in (dict(ref_images=[]),dict(hosted_urls=[self.image])):
            request={**self.payload,"video_backend":"hosted_direct","ref_images":refs,**changes}
            self.assertEqual(self.api.post("/api/hosted/generate",json=request).status_code,400)
        local=temp_media.DirectMedia()
        with self.assertRaisesRegex(ValueError,"已变更"):
            local.stage(files[0],"0"*64)
        uri=local.stage(files[0])
        with self.assertRaises(ValueError):
            h.validate_links([str(uri)],1)
        for images in ([str(uri)],[uri,self.image]):
            with self.assertRaises(ValueError):
                h.payload({"slots":9,"workflow":h.U24,"resolution":"480p竖"},"test",1,images,1)
        self.swap(h,"MAX_INLINE_BYTES",len(uri)+1)
        job=self.run_one("failed",ref_images=refs,video_backend="hosted_direct")
        self.assertIn("直传上限",job["message"])
        self.assertFalse(job.get("submitting"))
        self.assertFalse(self.posts or self.reads or self.downloads)

    def test_public_upload_needs_fresh_consent_and_is_not_saved(self):
        ref = self.actor()
        request = dict(self.payload, video_backend="hosted_temp", ref_images=[ref], quality="hd")
        with patch.object(s, "TemporaryMedia", side_effect=self.forbidden):
            for changes in ({}, {"allow_public_upload":False},
                            {"allow_public_upload":True,"aspect_ratio":"1:1"},
                            {"allow_public_upload":True,"hosted_urls":[self.image]},
                            {"video_backend":"classic","quality":"hd"}):
                data = {**request,**changes}
                route = "/api/generate" if data["video_backend"]=="classic" else "/api/hosted/generate"
                self.assertEqual(self.api.post(route, json=data).status_code, 400)
            self.assertEqual(self.api.post("/api/prompt/preview", json=request).status_code, 200)
        self.assertFalse(self.posts)
        media = SimpleNamespace(stage=lambda path,digest: self.image, link=lambda key:key)
        self.swap(s, "TemporaryMedia", lambda:media)
        done = self.run_one(**request, allow_public_upload=True)
        self.assertEqual(done["hosted_quote"]["high_fen"],78)
        self.assertEqual(self.posts[0][0], h.FULL_HD)
        self.assertEqual(self.posts[0][1]["resolution"], "1080p竖")
        self.assertNotIn("allow_public_upload", done)
        self.assertNotIn(self.marker,s._checkpoint(self.key).read_text("utf8"))
        self.assertEqual(self.api.post("/api/hosted/generate", json=request).status_code, 200)
        self.assertEqual(len(self.posts), 1)

    def test_public_resume_retrieves_without_reupload_and_requires_new_approval(self):
        stages = []
        def stage(path, digest=None):
            stages.append(digest)
            return self.image
        self.swap(s, "TemporaryMedia", lambda: SimpleNamespace(stage=stage,link=lambda key:key))
        self.swap(config,"POLL_TIMEOUT_SEC",.02)
        self.fault = "second"
        self.assertEqual(self.story(video_backend="hosted_temp",ref_images=[self.actor()],
                                    allow_public_upload=True).status_code,200)
        self.wait_job(self.key,"paused")
        self.assertEqual(len(stages),2)
        self.assertEqual(self.resume().status_code,409)
        self.fault = ""
        self.assertEqual(self.resume(retrieve_only=True).status_code,200)
        self.wait_job(self.key,"paused")
        self.assertEqual((len(stages),len(self.posts)), (2,2))
        self.assertEqual(self.resume().status_code,409)
        self.assertEqual(self.resume(allow_public_upload=True).status_code,200)
        done = self.wait_job(self.key,"done")
        self.assertEqual(done["links"],["cut","frame","frame"])
        self.assertEqual((len(stages),len(self.posts)), (4,3))

    def test_temp_png_and_signed_link_verification(self):
        from module4_拼接 import end_frame
        path = end_frame(str(self.root/"shot.mp4"))
        name = "c"*32+".png"
        page = "https://tmpfiles.org/456/"+name
        signed = "https://tmpfiles.org/dl/123.sig/456/"+name
        received = []
        def transfer(client,method,url,**kw):
            self.assertNotIn("Authorization",kw.get("headers",{}))
            self.assertFalse(kw["allow_redirects"])
            if method == "POST":
                self.assertEqual(url,"https://tmpfiles.org/api/v1/upload")
                self.assertEqual(kw["data"],{"expire":"3600"})
                anonymous,data,mime=kw["files"]["file"]
                self.assertEqual((anonymous,mime),(name,"image/png"))
                received.append(data)
                result=Reply()
                result.json=lambda: {"status":"success","data":{"url":page}}
                return result
            if url==page:
                result=Reply()
                result.text=f'<a href="https://elsewhere.invalid/dl/a/456/{name}">x</a><a href="{signed}">get</a>'
                return result
            self.assertEqual(url,signed)
            return Reply(content=received[0] if self.fault!="corrupt" else b"not a png")
        self.swap(requests.Session,"request",transfer)
        with patch.object(temp_media.uuid,"uuid4",return_value=SimpleNamespace(hex="c"*32)):
            store=temp_media.TemporaryMedia()
            with self.assertRaises(ValueError):
                store.stage(path,"0"*64)
            key=store.stage(path)
            self.assertEqual(store.link(key),signed)
            self.fault="corrupt"
            with self.assertRaises(RuntimeError):
                store.link(key)
            self.assertEqual(len(received),1)

    def test_private_storage_uses_actual_tail_frame_and_one_writer_request(self):
        calls = []
        def stage(path, digest=None):
            calls.append((Path(path).read_bytes()[:8],digest))
            return str(len(calls))
        store = SimpleNamespace(stage=stage,link=lambda key:self.image+"&id="+key)
        self.swap(h,"PrivateMedia",lambda:store)
        caps=h.capabilities()
        self.swap(h,"capabilities",lambda:{**caps,"storage":True})
        with patch.object(planner,"generate_story_segments",return_value=planner._render(
                film(3),[],5,"9:16")) as writer:
            r=self.story(video_backend="hosted_s3",ref_images=[self.actor()],segments=[],
                         count=3,seconds=5,auto_plan=True)
            self.assertEqual(r.status_code,200,r.text)
            job=self.wait_job(self.key,"done")
            writer.assert_called_once()
        self.assertEqual(job["links"],["cut","frame","frame"])
        self.assertEqual(len(calls),3)
        self.assertEqual(calls[1][0],b"\x89PNG\r\n\x1a\n")
        self.assertIn("<Picture 2>",self.posts[1][1]["prompt"])
        self.assertEqual(self.posts[2][1]["ref_image_1"],self.image+"&id=3")
        self.assertNotIn(self.marker,json.dumps(job))

    def test_real_s3_signer_offline(self):
        if not h.importlib.util.find_spec("boto3"):
            self.skipTest("optional requirements-hosted.txt")
        from botocore.stub import Stubber, ANY
        os.environ.update(TSSL_HOSTED_S3_ENDPOINT="https://s3.example.org",
                          TSSL_HOSTED_S3_REGION="us-east-1", TSSL_HOSTED_S3_BUCKET="temp-bucket",
                          TSSL_HOSTED_S3_ACCESS_KEY="test-id", TSSL_HOSTED_S3_SECRET_KEY="test-secret")
        media=h.PrivateMedia()
        with Stubber(media.client) as stub:
            stub.add_response("put_object", {}, {"Bucket":"temp-bucket","Key":ANY,"Body":b"test",
                                                 "ContentType":"image/png"})
            path=self.root/"actor.png"
            path.write_bytes(b"test")
            key=media.stage(path)
            self.assertRegex(key,r"^tiansuluo-temp/[a-f0-9]{32}\.png$")
            parsed=urlsplit(media.link(key))
            self.assertEqual(parsed.path,"/temp-bucket/"+key)
            self.assertEqual(parse_qs(parsed.query)["X-Amz-Expires"],["3600"])
            stub.assert_no_pending_responses()

    def test_hosted_60s_ceiling_and_2k_budget(self):
        data=dict(seconds=10,auto_plan=True,segments=[],count=6,long_story=True)
        with patch.object(s, "_launch"):
            self.assertEqual(self.story(**data,quality="high",ref_images=[self.actor()],
                                        hosted_urls=[self.image]).status_code,400)
            self.assertEqual(self.story(**data).status_code,200)
        quote=s._jobs[self.key]["hosted_quote"]
        self.assertEqual((quote["low_fen"],quote["high_fen"]),(240,300))

    def test_interrupted_submit_restarts_unknown(self):
        self.fault="lost"
        self.run_one("unknown")
        saved=s._checkpoint(self.key)
        j=json.loads(saved.read_text("utf8"))
        j.update(status="generating",submitting=True)
        saved.write_text(json.dumps(j), encoding="utf8")
        self.reload()
        self.assertEqual(s._jobs[self.key]["status"],"unknown")
        self.assertEqual(self.resume().status_code,409)
        self.assertEqual(len(self.posts),1)

    def test_result_must_not_point_at_internal_service(self):
        self.swap(socket,"getaddrinfo",lambda *a,**kw:[(0,0,0,"",("127.0.0.1",443))])
        job=self.run_one("paused")
        self.assertEqual(job["prompt_id"],"remote-01")
        self.assertFalse(self.downloads)
