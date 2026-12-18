"""Offline graph, writer isolation and template tests."""
import json
from types import SimpleNamespace
from unittest.mock import MagicMock
from tests.support import Isolated, s, cast, config, video, patch, os, planner, film
import workflow_profiles as profiles
import writer


class Profiles(Isolated):
    def test_pick_actual_video_over_preview(self):
        outputs = {"preview":{"gifs":[{"filename":"preview.gif"}]},
                   "temp":{"images":[{"filename":"temp.mp4","type":"temp"}]},
                   "save":{"images":[{"filename":"still.png"},{"filename":"movie.mp4","subfolder":"v"}]}}
        extract = video.ComfyUIClient._extract_output
        self.assertEqual(extract({"outputs":outputs}), ("movie.mp4", "v", "output"))
        self.assertRaises(RuntimeError, extract, {"outputs":{"preview":outputs["preview"]}})

    def test_builtin_actions_require_exact_character(self):
        base = film(1)
        base["segments"][0]["summary"]="挥手"
        self.assertFalse(planner._align_actions(base, ["<Subject 1> is 天素罗号. 一艘纸船"]))
        self.assertFalse(planner._align_actions(base, ["<Subject 1> is 小木. 天素罗的朋友"]))
        self.assertTrue(planner._align_actions(base, ["<Subject 1> is 天素罗 in <Picture 1>."]))

    def test_h3_graph_removes_samples_and_super_resolution(self):
        wf=video.load_workflow_template()
        source=video.media_inputs(wf)
        source.update(ref_image_8="sample.png",ref_video_0="stale.mp4",ref_audio_0="unused.mp3",prompt="old")
        item={"prompt":"original","duration_sec":4,"seed":34,"quality":"draft","ref_images":["one.png","two.png"]}
        result=video.inject_prompt(wf,item)
        self.assertNotIn("sample.png",str(result))
        self.assertNotIn("unused.mp3",str(result))
        self.assertNotIn("stale.mp4",str(result))
        self.assertEqual(source["prompt"],"old")
        self.assertFalse(any(n["class_type"]=="RTXVideoSuperResolution" for n in result.values()))
        self.assertEqual(video.media_inputs(result)["megapixels"],.41)
        refs=next(n["inputs"] for n in result.values() if n["class_type"]=="MiniMaxH3ReferenceToVideo")
        self.assertEqual([k for k in refs if k.startswith("ref_images.")],
                         ["ref_images.ref_image_0","ref_images.ref_image_1"])
        self.assertEqual(len([k for k in video.media_inputs(result) if k.startswith("ref_image_")]),9)

    def test_unique_motion_context_and_trim(self):
        job="a"*32
        for i in range(3):
            wf=video.inject_prompt(video.load_workflow_template(),{"prompt":"a","duration_sec":5})
            changed=video.with_motion(wf,job,i,load=i>0,save=i<2)
            nodes={n["class_type"]:n["inputs"] for n in changed.values()}
            save=nodes.get("MiniMaxH3MotionContextSaveLatent")
            load=nodes.get("MiniMaxH3MotionContextLoadLatent")
            self.assertEqual(load is not None,i>0)
            self.assertEqual(save is not None,i<2)
            if save:
                self.assertIn(job,save["filename_prefix"])
                self.assertEqual(save["clip_index"],i+1)
            if load:
                self.assertEqual(load["clip_index"],i)
                self.assertIn(job,load["latent_path"])
                self.assertEqual(nodes["MiniMaxH3MotionContext"]["context_length"],"22")
                self.assertEqual(nodes["MiniMaxH3ReferenceToVideo"]["length"],141)
                self.assertTrue(nodes["MiniMaxH3MotionContextTrim"]["match_tail"])
                out=nodes["ZealmanVideoOutput"]
                self.assertEqual(out["images"][0],out["audio"][0])
            for node in changed.values():
                for value in node["inputs"].values():
                    if isinstance(value,list) and len(value)==2:
                        self.assertIn(value[0],changed)

    def test_custom_scalar_bindings_and_missing_targets(self):
        wf={"3":{"class_type":"Example","inputs":{"text":"old","frames":12,"seed":5,
            "width":12,"height":12,"input":"old.png"}}}
        bindings={"name":"mock","prompt":["3","text"],"frames":["3","frames"],"seed":["3","seed"],
                  "height":["3","height"],"width":["3","width"],"images":[["3","input"]],
                  "fps":24,"stride":4,"offset":1}
        graph=self.root/"wf.json";mapping=self.root/"mapping.json"
        graph.write_text(json.dumps(wf),encoding="utf8")
        mapping.write_text(json.dumps(bindings),encoding="utf8")
        with patch.dict(os.environ,TSSL_WORKFLOW_BINDINGS=str(mapping),TSSL_WORKFLOW_PATH=str(graph)):
            self.assertEqual(profiles.selected(),"custom")
            self.assertEqual(video.image_limit(),1)
            self.assertFalse(video.frame_available(0))
            self.assertRaises(ValueError,video.validate_template,wf,0,False)
            video.validate_template(wf,1,False)
            updated=video.inject_prompt(video.load_workflow_template(),
                dict(prompt="shot",duration_sec=5,seed=70,ref_images=["fresh.png"],aspect_ratio="16:9"))
            self.assertEqual(updated["3"]["inputs"],dict(text="shot",width=1024,height=576,seed=70,
                                                      frames=121,input="fresh.png"))
            for target in (["8","missing"], ["3","text"]):
                mapping.write_text(json.dumps(dict(bindings,seed=target)),encoding="utf8")
                self.assertRaises(ValueError,video.validate_template,wf,1,False)
            bindings["prompt"]=["4","text"]
            mapping.write_text(json.dumps(bindings),encoding="utf8")
            self.assertRaises(ValueError,video.validate_template,wf,1,False)

    def test_wan_optional_start_image_and_plain_language(self):
        actor=self.actor()
        entries,_=cast.prepare([actor])
        text=planner._render(film(1),cast.definitions(entries),5,"9:16")["segments"][0]["prompt"]
        with patch.dict(os.environ,TSSL_WORKFLOW="wan22"):
            wf=video.load_workflow_template()
            empty=video.inject_prompt(wf,dict(prompt=text,duration_sec=5))
            self.assertNotIn("7",empty)
            self.assertNotIn("start_image",empty["8"]["inputs"])
            self.assertEqual(empty["8"]["inputs"]["length"],121)
            self.assertIn("绿色纸球",empty["5"]["inputs"]["text"])
            self.assertNotIn("Picture",empty["5"]["inputs"]["text"])
            self.assertNotIn("retention_analysis",empty["5"]["inputs"]["text"])
            with_image=video.inject_prompt(wf,dict(prompt="hi",duration_sec=4,ref_images=["pose.png"]))
            self.assertEqual(with_image["7"]["inputs"]["image"],"pose.png")
            self.assertTrue(video.frame_available(1))
            self.assertEqual(video.image_limit(),1)
            cli=MagicMock()
            def options(url,timeout):
                kind=url.split("/")[-1]
                k=next(k for k,node in wf.items() if node["class_type"]==kind)
                field=profiles.WAN_MODELS[k][0]
                return SimpleNamespace(raise_for_status=lambda:None,json=lambda:{
                    kind:{"input":{"required":{field:[["wan/"+wf[k]["inputs"][field]]]}}}})
            cli.session.get.side_effect=options
            self.assertTrue(all(p.startswith("wan/") for p in profiles.resolve_wan_models(wf,cli).values()))

    def test_invalid_config_and_priority(self):
        with patch.dict(os.environ,TSSL_WORKFLOW="custom"):
            self.assertRaises(ValueError,video.load_workflow_template)
        with patch.dict(os.environ,TSSL_WRITER="auto"):
            self.assertEqual(writer.provider(),"external")
            self.swap(config,"LLM_BASE_URL","")
            with patch.object(writer,"local_files",return_value=(None,self.root/"none")):
                self.assertEqual(writer.provider(),"autodl")
        with patch.dict(os.environ,TSSL_WRITER="external"):
            self.assertRaises(RuntimeError,writer.complete,"s","u")
