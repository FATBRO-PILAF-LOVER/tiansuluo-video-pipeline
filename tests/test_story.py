"""Regression tests for real video assembly, draft integrity and idempotent recovery."""
from tests.support import *


class RolesAndStories(Isolated):
    def test_image_detail_is_bound_to_content_and_final_prompt(self):
        actor = self.actor()
        path = "/api/characters/阿圆/appearance/pose.png"
        original = self.api.get(path).json()
        self.assertEqual(original["detail"], "")
        detail = "正圆的透明球体，内部固定三枚小铃。"
        self.assertEqual(self.api.put(path, json=dict(original, detail=detail)).status_code, 200)
        self.assertEqual(self.api.get(path).json()["detail"], detail)
        (Path(config.UPLOAD_DIR)/"river.png").write_bytes(b"river")
        refs = [{"kind":"env","image":"river.png"},actor]
        entries, _ = cast.prepare(refs)
        with patch.object(planner.writer, "complete", return_value=json.dumps(film(2))) as write:
            result = planner.generate_story_segments("许多圆球", entries=entries, count=2, seconds=5)
        self.assertIn(detail, write.call_args.args[1])
        for seg in result["segments"]:
            self.assertIn("<Subject 1> 阿圆 = <Picture 2>",seg["prompt"])
            self.assertEqual(seg["prompt"].count(detail),1)
            self.assertNotIn("no duplicate subjects",seg["prompt"])
        with patch.object(planner.writer, "complete", return_value=json.dumps(film(1))):
            single = planner.generate_script("许多圆球", entries=entries, duration=5)
        self.assertIn(detail,single)
        self.assertNotIn(detail,cast.bind("原文", entries))
        self.assertNotIn(detail,character_lib.get_character("阿圆")["description"])
        (Path(config.CHARACTER_LIB_DIR)/"阿圆"/"pose.png").write_bytes(b"replacement")
        self.assertEqual(self.api.put(path, json=original).status_code,409)
        self.assertEqual(self.api.get(path).json()["detail"], "")
        self.assertIn(self.api.get(path.replace("pose.png","info.json")).status_code,(400,404))

    def test_strengthen_old_script_without_writing_or_submitting(self):
        ref = self.actor()
        entries, _ = cast.prepare([ref])
        script = cast.bind("自定义镜头",entries)
        body = dict(theme="主题",script=script,ref_images=[ref],cast_id=cast.fingerprint(entries))
        with patch.object(planner.writer,"complete",side_effect=AssertionError("unexpected writer")):
            stronger = self.api.post("/api/prompt/strengthen",json=body).json()["script"]
            self.assertIn("Visual match: <Subject 1> 阿圆 = <Picture 1>", stronger)
            self.assertIn("自定义镜头", stronger)
            for backend in ("classic","hosted"):
                edited = dict(body, script=stronger, video_backend=backend)
                self.assertEqual(self.api.post("/api/prompt/strengthen",json=edited).json()["script"],stronger)
                self.assertEqual(self.api.post("/api/prompt/preview",json=edited).json()["script"],stronger)
                self.assertEqual(self.api.post("/api/prompt/preview",json=body).json()["script"],script)
            self.assertFalse(s._jobs)

    def test_chapter_offsets_follow_output_frames(self):
        clips = [{"fps":24, "frames":n} for n in [124, 119, 119, 119]]
        result = {"fps":24, "frames":481}
        self.assertEqual(media.chapter_starts(clips,result), [0,124/24,243/24,362/24])
        # Per-clip rounding must match concat_shots, even across different frame rates.
        mixed = [{"fps":30, "frames":31}, {"fps":0, "seconds":1.4}, {"fps":25,"frames":25}]
        self.assertEqual(media.chapter_starts(mixed,dict(result,frames=83)),[0,25/24,59/24])
        for unknown in (None, [], clips[:1], [{},{}], mixed):
            self.assertEqual(media.chapter_starts(unknown,result),[])

    def test_image_numbers_and_text_only_actor(self):
        actor=self.actor()
        character_lib.create_character("小蓝","一朵蓝色小花")
        (Path(config.UPLOAD_DIR)/"river.png").write_bytes(b"river")
        refs=[{"kind":"env","image":"river.png"},{"folder":"小蓝","kind":"char"},actor]
        entries,paths=cast.prepare(refs)
        self.assertEqual([e["picture"] for e in entries],[1,None,2])
        self.assertEqual(len(paths),2)
        bound=cast.bind("躲雨",entries)
        self.assertIn("阿圆 in <Picture 2>",bound)
        self.assertIn("一朵蓝色小花",bound)
        self.assertIn("location in <Picture 1>",bound)
        self.assertNotIn("天素罗",bound)
        self.assertEqual(bound,cast.bind(bound,entries))
        self.assertEqual(cast.definitions([],"summer forest"),[])
        self.assertNotIn("Picture",cast.bind("躲雨",[entries[1]]))

    def test_invalid_references_are_rejected_before_any_call(self):
        actor=self.actor()
        for refs in [[actor,actor],[{"image":"../file.jpg"}],[{"folder":".."}],
                     [{"kind":"env","image":"a.png"}]*3,[{"image":"a.wav"}],
                     [dict(actor,image="missing.png")]]:
            with self.subTest(refs=refs):
                self.assertEqual(self.api.post("/api/prompt/preview",json={"theme":"walk","ref_images":refs}).status_code,400)
        self.assertEqual(self.api.post("/api/generate",json={"theme":"test","script":"<Picture 2>","ref_images":[actor]}).status_code,400)
        self.assertFalse(s._jobs)

    def test_edit_conflict_including_in_place_image_change(self):
        actor=self.actor()
        body={"theme":"摇晃","ref_images":[actor]}
        for change in ("image","description"):
            preview=self.api.post("/api/prompt/preview",json=body).json()
            if change=="image":
                (Path(config.CHARACTER_LIB_DIR)/"阿圆"/"pose.png").write_bytes(b"replaced")
            else:
                character_lib.update_character("阿圆",description="changed")
            r=self.api.post("/api/generate",json={**body,"script":preview["script"],"cast_id":preview["cast_id"]})
            self.assertEqual(r.status_code,400)
        self.assertFalse(s._jobs)

    def test_compiled_script_limit_and_story_arc(self):
        actor=self.actor()
        refs={"ref_images":[actor]}
        remote=FakeRemote([],4)
        with patch.object(requests.Session,"request",side_effect=remote.request):
            response=self.api.post("/api/story/optimize",json={**refs,"outline":"顺流而下","count":4,"seconds":5})
            self.assertEqual(response.status_code,200,response.text[:250])
            script=response.json()["segments"]
            self.assertEqual(len(script),4)
            self.assertTrue(all(a["ending"]==b["opening"] for a,b in zip(script,script[1:])))
            for item in script:
                self.assertIn("绿色纸球",item["prompt"])
                self.assertIn("<Picture 1>",item["prompt"])
                self.assertNotIn("天素罗",item["prompt"])
            self.assertIn("绿色纸球",remote.writes[0]["json"]["messages"][1]["content"])
            self.assertEqual(self.api.post("/api/story/optimize",json={**refs,"outline":"a","count":5,"seconds":10}).status_code,400)
            self.assertEqual(self.api.post("/api/story/generate",json={"segments":script*2}).status_code,422)
            self.assertEqual(self.api.post("/api/story/generate",json={"auto_plan":True,"outline":"a","count":5,"seconds":10}).status_code,400)
            self.assertEqual(len(remote.writes),1)

    def test_repeated_action_or_malformed_response(self):
        bad=film(2)
        bad["segments"][0]["action"]=bad["segments"][1]["action"]
        for text in ("", "{}", "not-json", json.dumps(bad),json.dumps(film(3))):
            with self.assertRaises(ValueError):
                planner._parse_plan(text,2)

    def test_async_draft_cached_across_refresh(self):
        remote=FakeRemote([],1)
        path="/api/drafts/"+"c"*32
        req={"mode":"single","theme":"summer","duration_sec":5,"ref_images":[self.actor()]}
        with patch.object(requests.Session,"request",side_effect=remote.request):
            self.assertEqual(self.api.post(path,json=req).status_code,200)
            for _ in range(40):
                record=self.api.get(path).json()
                if record["status"]!="writing":break
                time.sleep(.03)
            self.assertEqual(record["status"],"done",record.get("message"))
            self.assertEqual(self.api.post(path,json=req).json(),record)
            self.assertIn("白色围巾",record["result"]["script"])
            self.assertEqual(self.api.post(path,json=dict(req,theme="test")).status_code,409)
            self.assertEqual(len(remote.writes),1)
            self.assertFalse(remote.posts)


class EndToEnd(Isolated):
    def setUp(self):
        super().setUp()
        self.actor_ref=self.actor()
        self.fake=FakeRemote([sample(self.root/"blue.mp4","blue"),sample(self.root/"red.mp4","red",True)])
        mock=patch.object(requests.Session,"request",side_effect=self.fake.request)
        mock.start()
        self.addCleanup(mock.stop)
        self.key="b"*32
        self.raw={"theme":"游玩","script":"在草地上转圈","ref_images":[self.actor_ref],"request_id":self.key}

    def test_real_mp4_single_and_range(self):
        response=self.api.post("/api/generate",json=self.raw)
        self.assertEqual(response.status_code,200,response.text[:160])
        job=self.wait_job(self.key,"done")
        self.assertEqual(job["media"]["frames"],12)
        self.assertEqual(job["chapter_starts"],[])
        self.assertEqual(job["media"]["width"]*16,job["media"]["height"]*9)
        text=video.media_inputs(self.fake.posts[0]["prompt"])["prompt"]
        self.assertIn("白色围巾",text)
        self.assertIn(self.raw["script"],text)
        self.assertFalse(self.fake.writes)
        self.assertEqual(job["cast_id"],cast.fingerprint(job["cast"]))
        self.assertEqual(self.api.put("/api/jobs/"+self.key+"/title",json={"title":"  "}).status_code,400)
        self.assertEqual(self.api.put("/api/jobs/"+self.key+"/title",json={"title":"新标题"}).status_code,200)
        self.assertEqual(self.api.get("/api/jobs").json()["jobs"][0]["title"],"新标题")
        self.assertEqual(self.api.get("/api/generate/"+self.key).json()["theme"],self.raw["theme"])
        part=self.api.get("/api/video/"+self.key,headers={"Range":"bytes=0-31"})
        self.assertEqual(part.status_code,206)
        self.assertEqual(len(part.content),32)
        self.assertIn(b"ftyp",part.content)
        self.assertEqual(self.api.post("/api/generate",json=self.raw).json()["status"],"done")
        self.assertEqual(self.api.post("/api/generate",json=dict(self.raw,theme="x")).status_code,409)
        self.assertEqual(len(self.fake.posts),1)

    def test_auto_story_retake_and_concat(self):
        request={"auto_plan":True,"transition":"auto","ref_images":[self.actor_ref],
                 "outline":"过桥","seconds":4,"count":3,"request_id":self.key}
        result=self.api.post("/api/story/generate",json=request)
        self.assertEqual(result.status_code,200,result.text[:240])
        job=self.wait_job(self.key,"done")
        self.assertEqual(job["links"],["cut","frame","frame"])
        self.assertEqual(len(self.fake.posts),3)
        self.assertEqual(len(self.fake.writes),1)
        self.assertEqual(len(self.fake.uploads),3)
        self.assertEqual(job["media"]["frames"],36)
        self.assertEqual(job["chapter_starts"],[0,.5,1])
        self.assertTrue(job["media"]["audio"])
        self.assertAlmostEqual(job["media"]["seconds"],1.5,delta=.03)
        self.assertEqual(len(set(job["prompt_ids"])),3)
        for i,post in enumerate(self.fake.posts):
            params=video.media_inputs(post["prompt"])
            self.assertIn("白色围巾",params["prompt"])
            self.assertEqual(params["ref_image_0"],"ref1.png")
            if i:
                self.assertIn("<Picture 2>",params["prompt"])
                self.assertTrue(self.fake.uploads[i].startswith(b"\x89PNG"))
        first=self.api.get("/api/story/segment/"+self.key+"?index=0")
        self.assertEqual(first.content,self.fake.clips[0])
        segments=job["story"]["segments"]
        segments[-1]["prompt"]="A different ending"
        retake=dict(request,request_id="a"*32,segments=segments,auto_plan=False,
                    reuse_count=2,source_job_id=self.key)
        response=self.api.post("/api/story/generate",json=retake)
        self.assertEqual(response.status_code,200,response.text[:210])
        revised=self.wait_job("a"*32,"done")
        self.assertEqual(revised["segment_paths"][:2],job["segment_paths"][:2])
        self.assertEqual(revised["chapter_starts"],[0,.5,1])
        self.assertEqual(len(self.fake.posts),4)
        self.assertEqual(len(revised["prompt_ids"]),1)
        self.assertNotEqual(Path(job["output_path"]),Path(revised["output_path"]))
        segments[0]["prompt"]="edited"
        changed=dict(retake,request_id="e"*32)
        self.assertEqual(self.api.post("/api/story/generate",json=changed).status_code,400)

    def test_poll_timeout_survives_restart_and_resume_without_resubmit(self):
        self.fake.omit_history=True
        self.swap(config,"POLL_TIMEOUT_SEC",.08)
        self.api.post("/api/generate",json=self.raw)
        job=self.wait_job(self.key,"paused")
        self.assertTrue(job["prompt_id"])
        s._jobs.clear()
        s._restore_jobs()
        self.fake.omit_history=False
        self.api.post("/api/generate/"+self.key+"/resume")
        self.wait_job(self.key,"done")
        self.assertEqual(len(self.fake.posts),1)

    def test_wan_story_starts_next_clip_on_actual_tail(self):
        import workflow_profiles as profiles
        with patch.dict(os.environ, TSSL_WORKFLOW="wan22"), patch.object(profiles,"resolve_wan_models",return_value={}):
            req = {"auto_plan":True,"transition":"auto","ref_images":[self.actor_ref],
                   "outline":"回家","seconds":4,"count":3,"request_id":self.key}
            self.assertEqual(self.api.post("/api/story/generate",json=req).status_code,200)
            job = self.wait_job(self.key,"done")
            self.assertEqual(job["links"],["cut","frame","frame"])
            self.assertEqual(job["media"]["frames"],36)
            self.assertEqual(len(self.fake.posts),3)
            for i, post in enumerate(self.fake.posts, 1):
                graph=post["prompt"]
                self.assertEqual(graph["7"]["inputs"]["image"], f"ref{i}.png")
                self.assertIn("白色围巾",graph["5"]["inputs"]["text"])
                self.assertNotIn("Picture",graph["5"]["inputs"]["text"])
                self.assertNotIn("MiniMaxH3",str(graph))
                if i>1:
                    self.assertTrue(self.fake.uploads[i-1].startswith(b"\x89PNG"))

    def test_unknown_commit_no_unverified_retries(self):
        self.fake.unknown=True
        self.fake.omit_history=True
        self.api.post("/api/generate",json=self.raw)
        job=self.wait_job(self.key,"unknown")
        self.assertIsNone(job["prompt_id"])
        url="/api/generate/"+self.key+"/resume"
        self.api.post(url)
        self.wait_job(self.key,"unknown")
        self.assertEqual(len(self.fake.posts),1)
        self.fake.omit_history=False
        self.api.post(url)
        job=self.wait_job(self.key,"done")
        self.assertEqual(job["prompt_ids"],["pid-1"])
        self.assertEqual(len(self.fake.posts),1)

    def test_lost_receipt_recovers_once_from_history_without_operator(self):
        self.fake.unknown = True
        self.api.post("/api/generate", json=self.raw)
        job = self.wait_job(self.key, "done")
        self.assertEqual(job["recovered"], [1])
        self.assertEqual(job["prompt_ids"], ["pid-1"])
        self.assertEqual(len(self.fake.posts), 1)
