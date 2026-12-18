"""Only in-process clients, isolated data, fake external endpoints. Never read user credentials."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch
from types import SimpleNamespace

for k in list(os.environ):
    if k.startswith("TSSL_"):
        os.environ.pop(k)
os.environ["TSSL_ENV_FILE"] = ""
os.environ["TSSL_ALLOWED_HOSTS"] = "127.0.0.1,localhost,testserver"
os.environ["TSSL_AUTODL_TOKEN"] = ""
os.environ["TSSL_COMFYUI_URL"] = "http://comfy.invalid"
os.environ["TSSL_WRITER"] = "external"
os.environ["TSSL_LLM_BASE_URL"] = "http://writer.invalid/v1"
os.environ["TSSL_LLM_MODEL"] = "test-writer"

import requests
from fastapi.testclient import TestClient

import server as s
import config
import module1_编剧 as planner
import module3_生成 as video
import module4_拼接 as media
import autodl_control as cloud
import character_lib
import cast


def film(n):
    return {"title": "小船", "setting": "A river", "motif": "A paper boat",
            "start_frame": "On the shore",
            "segments": [{"summary": f"小船漂到第{i}座桥", "camera": "tracking",
                          "action": f"pass under bridge {i}", "end_frame": f"under bridge {i}",
                          "sound": "water"} for i in range(n)]}


class Isolated(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        for k in ("REFS_DIR", "OUTPUTS_DIR", "FINAL_DIR", "LOGS_DIR", "PROMPTS_DIR",
                  "CHARACTER_LIB_DIR", "UPLOAD_DIR"):
            self.swap(config, k, str(self.root/k))
        config.ensure_dirs()
        self.swap(s, "_jobs", {})
        self.swap(s, "watchdog", s.Watchdog())
        self.swap(s, "_active_instance_uuid", None)
        self.swap(s, "_owned", False)
        self.swap(s, "_closing", False)
        self.swap(s, "_pending", False)
        self.swap(cloud, "TOKEN", "")
        self.swap(cloud, "INSTANCE_UUID", "")
        self.swap(config, "COMFYUI_BASE_URL", "http://comfy.invalid")
        self.swap(config, "COMFYUI_TOKEN", "")
        self.swap(config, "LLM_BASE_URL", "http://writer.invalid/v1")
        self.swap(config, "LLM_API_KEY", "")
        self.swap(config, "POLL_INTERVAL_SEC", .01)
        self.swap(config, "POLL_TIMEOUT_SEC", 1)
        self.api = TestClient(s.app)
        self.addCleanup(self.api.close)
        self.deny = patch.object(requests.Session, "request", side_effect=AssertionError("Unexpected network"))
        self.deny.start()
        self.addCleanup(self.deny.stop)

    def swap(self, obj, name, value):
        patcher = patch.object(obj, name, value)
        patcher.start()
        self.addCleanup(patcher.stop)

    def wait_job(self, jid, wanted, timeout=90):
        deadline = time.monotonic()+timeout
        while time.monotonic()<deadline:
            job = self.api.get("/api/generate/"+jid).json()
            if job["status"] in ("done", "failed", "paused", "unknown") and not s.watchdog._active_jobs:
                self.assertEqual(job["status"], wanted, job["message"])
                return job
            time.sleep(.05)
        self.fail("worker still active")

    def actor(self):
        character_lib.create_character("阿圆", "绿色纸球，白色围巾")
        path = Path(config.CHARACTER_LIB_DIR)/"阿圆"/"pose.png"
        path.write_bytes(b"test image")
        return {"folder":"阿圆", "kind":"char", "image":path.name}


def sample(path, color, sound=False):
    ff = media._ffmpeg_path()
    args = [ff,"-nostdin","-loglevel","error","-f","lavfi","-i",f"color={color}:s=96x176:r=24:d=0.5"]
    if sound:
        args += ["-f","lavfi","-i","sine=frequency=360:duration=0.55","-c:a","aac"]
    subprocess.run(args+["-c:v","libx264","-threads","1","-pix_fmt","yuv420p",str(path)],check=True)
    return path.read_bytes()


class FakeRemote:
    """Exercise requests payloads and downloads using actual tiny MP4s, without a network."""
    def __init__(self, clips, count=3):
        self.clips, self.count = clips, count
        self.writes, self.uploads, self.posts = [], [], []
        self.unknown = False
        self.omit_history = False

    def request(self, method, url, **kwargs):
        def reply(obj, status=200, payload=b""):
            return SimpleNamespace(json=lambda:obj, status_code=status,
                                   content=payload, headers={"Content-Type":"video/mp4"},
                                   raise_for_status=lambda:None)
        if url=="http://writer.invalid/v1/chat/completions":
            self.writes.append(kwargs)
            return reply({"choices":[{"message":{"content":json.dumps(film(self.count))}}]})
        prefix="http://comfy.invalid/"
        if not url.startswith(prefix):
            raise AssertionError("Off-site request blocked")
        route=url[len(prefix):]
        if route=="object_info/ZealmanH3PickReferenceMedia":
            return reply({route.split("/")[1]:{"input":{"required":{
                "aspect_ratio":[["16:9 (Wide)", "9:16 (Vertical)", "1:1 (Square)"]]}}}})
        if route.startswith("object_info/"):
            return reply({})
        if route=="upload/image":
            self.uploads.append(kwargs["files"]["image"][1].read())
            return reply({"name":f"ref{len(self.uploads)}.png"})
        if route=="prompt":
            self.posts.append(kwargs["json"])
            if self.unknown:
                raise requests.Timeout()
            return reply({"prompt_id":f"pid-{len(self.posts)}"})
        if route=="queue":
            return reply({"queue_running":[], "queue_pending":[]})
        if route=="history":
            rows={} if self.omit_history else {
                "pid-1":{"prompt":[0, "pid-1", {}, {"client_id":self.posts[0]["client_id"]}]}}
            return reply(rows)
        if route.startswith("history/"):
            if self.omit_history:
                return reply({})
            pid=route.split("/")[1]
            item={"filename":pid+".mp4","type":"output"}
            return reply({pid:{"status":{"completed":True},"outputs":{"42":{"images":[item]}}}})
        if route=="view":
            i=int(kwargs["params"]["filename"].split("-")[1].split(".")[0])-1
            return reply({},payload=self.clips[i%len(self.clips)])
        raise AssertionError("Unexpected route: " + route)
