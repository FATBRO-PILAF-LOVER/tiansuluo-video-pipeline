"""No CLI, network, credentials or real submissions."""
from pathlib import Path
import json

from tests.support import Isolated, s, config, film, planner, media, sample
import libtv


class LibTV(Isolated):
    def setUp(self):
        super().setUp()
        self.key = "c"*32
        self.body = dict(request_id=self.key,libtv_project="test-project",video_backend="libtv",
                         confirm_libtv=True,quality="standard",aspect_ratio="9:16")
        self.single = dict(theme="散步",script="保持原稿",duration_sec=6)
        self.calls = []
        self.fail = None
        self.sample = sample(self.root/"sample.mp4","red",True)
        self.swap(libtv,"capabilities",lambda:dict(installed=True,signed_in=True,model=libtv.MODEL_NAME))
        self.swap(libtv,"run",self.invoke)
        for obj,k in [(s,"_pipeline"), (s,"_hosted_pipeline"),(s.watchdog,"job_started"),
                      (s.watchdog,"job_finished"), (s,"_shutdown_after")]:
            self.swap(obj,k,self.forbidden)

    def forbidden(self,*args,**kwargs):
        raise AssertionError("No instance operations or AutoDL calls allowed")

    def invoke(self,*args,**kwargs):
        self.calls.append(args)
        self.assertNotIn("--run",args)
        self.assertNotIn("-r",args)
        if self.fail==args[0]:
            raise RuntimeError("模拟连接中断")
        if args[0]=="model":
            return json.dumps(dict(schema=dict(modelName=libtv.MODELS[args[1]],properties=dict(
                resolution={"enum":[{"value":"720p"}]},ratio={"enum":[{"value":"adaptive"},"9:16"]},
                duration=dict(min=4,max=30), modeType={"items":{"image2video":[1,10]}}))))
        if args[:2]==("project","list"):
            return json.dumps({"projectMetaList":[{"id":55,"name":"画布","uuid":"test-project","ownerId":"private"}]})
        self.assertIn("test-project",args)
        if args[0]=="project":
            return json.dumps({"projectUuid":"test-project"})
        if args[0]=="upload":
            self.assertTrue(Path(args[args.index("-f")+1]).read_bytes().startswith(b"\x89PNG"))
        if args[0]=="download":
            (Path(args[args.index("-o")+1])/"video.mp4").write_bytes(self.sample)
        return b"{}"

    def send(self,**changes):
        return self.api.post("/api/hosted/generate",json={**self.body,**self.single,**changes})

    def resume(self,**changes):
        return self.api.post("/api/generate/"+self.key+"/resume",json=changes)

    def test_project_privacy_and_constraints(self):
        r=self.api.post("/api/libtv/projects",json={})
        self.assertEqual(r.json()["projects"],[{"name":"画布","id":"test-project"}])
        self.assertNotIn("private",r.text)
        self.calls.clear()
        for data in (dict(confirm_libtv=False),dict(libtv_project="--run"),dict(libtv_project=""),dict(libtv_project="use"),
                     dict(quality="hd"),dict(duration_sec=2),dict(shutdown_after=True),
                     dict(hosted_urls=["https://example.org"]),dict(allow_public_upload=True)):
            self.assertIn(self.send(**data).status_code,(400,422))
        self.assertFalse(self.calls or s._jobs)

    def test_local_images_order_and_recovery(self):
        ref=self.actor()
        path=Path(config.CHARACTER_LIB_DIR)/ref["folder"]/ref["image"]
        path.write_bytes(Path(media.end_frame(str(self.root/"sample.mp4"))).read_bytes())
        (Path(config.UPLOAD_DIR)/"scene.png").write_bytes(path.read_bytes())
        args=dict(ref_images=[ref,dict(kind="env",image="scene.png")],script="--run <Picture 1> and <Picture 2>")
        self.assertEqual(self.send(**args).status_code,200)
        j=self.wait_job(self.key,"paused")
        self.assertEqual(j["libtv_prepared"],1)
        node=self.calls[-1]
        edges=[node[i+1] for i,x in enumerate(node) if x=="--left"]
        self.assertEqual(edges,[a[1] for a in self.calls if a[0]=="upload"])
        self.assertIn("{{Image 1}} and {{Image 2}}",node[-1])
        self.assertIn("model=Seedance 2.6 Flash",node)
        self.assertNotIn("confirm_libtv",j)
        self.assertEqual(self.send(**args).status_code,200)
        self.assertEqual(self.resume().status_code,409)
        self.assertEqual(self.resume(retrieve_only=True,task_id="123456789").status_code,409)
        self.fail="download"
        self.assertEqual(self.resume(retrieve_only=True).status_code,200)
        self.wait_job(self.key,"paused")
        s._jobs.clear()
        s._restore_jobs()
        self.fail=None
        self.assertEqual(self.resume(retrieve_only=True).status_code,200)
        self.assertEqual(self.wait_job(self.key,"done")["media"]["frames"],12)
        self.assertEqual([a[0] for a in self.calls],["project","model","upload","upload","node","download","download"])

    def test_story_download_and_merge(self):
        seg=planner._render(film(3),[],5,"9:16")["segments"]
        r=self.api.post("/api/hosted/story/generate",json=dict(self.body,segments=seg,outline="小船"))
        self.assertEqual(r.status_code,200,r.text)
        j=self.wait_job(self.key,"paused")
        self.assertEqual(j["links"],["cut"]*3)
        self.assertEqual(len(set(j["libtv_nodes"])),3)
        self.assertEqual(self.resume(retrieve_only=True).status_code,200)
        j=self.wait_job(self.key,"done")
        self.assertEqual(j["media"]["frames"],36)
        self.assertEqual([x["prompt_id"] for x in j["clips"]],j["libtv_nodes"])

    def test_interrupted_node_does_not_repeat(self):
        self.fail="node"
        self.assertEqual(self.send().status_code,200)
        j=self.wait_job(self.key,"paused")
        self.assertEqual(j["libtv_prepared"],0)
        self.assertEqual(self.resume(retrieve_only=True).status_code,200)
        self.wait_job(self.key,"done")
        self.assertEqual(sum(c[0]=="node" for c in self.calls),1)

    def test_mismatch_before_upload(self):
        self.assertEqual(self.send(quality="high").status_code,200)
        self.wait_job(self.key,"failed")
        self.assertEqual([a[0] for a in self.calls],["project","model"])

    def test_mini_selection_is_explicit_and_limited(self):
        for changes in [dict(libtv_model="invalid"),dict(libtv_model=libtv.MINI_KEY,duration_sec=16),
                        dict(libtv_model=libtv.MINI_KEY,quality="high")]:
            self.assertEqual(self.send(**changes).status_code, 400)
        self.assertFalse(self.calls)
        self.assertEqual(self.send(libtv_model=libtv.MINI_KEY).status_code, 200)
        job=self.wait_job(self.key, "paused")
        self.assertEqual(job["workflow_id"],libtv.MINI_KEY)
        self.assertIn("model=StarVideo 2.0 Mini",self.calls[-1])
        self.assertEqual(self.send().status_code, 409)

    def test_wrong_canvas_stops_before_upload(self):
        def wrong(*args, **kwargs):
            self.calls.append(args)
            return b'{"projectUuid":"other"}'
        self.swap(libtv, "run", wrong)
        self.assertEqual(self.send().status_code, 200)
        self.wait_job(self.key, "failed")
        self.assertEqual(self.calls, [("project","test-project")])
