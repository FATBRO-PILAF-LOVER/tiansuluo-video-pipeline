"""Tiny pinned packages and a local-only download double. Never touch an installed writer."""
import hashlib
import io
import os
import threading
import time
import zipfile
from unittest.mock import patch

from tests.support import Isolated, config, s
import setup_writer as setup
import writer
from writer_install import WriterInstaller


def digest(data):
    return hashlib.sha256(data).hexdigest()


class Download:
    def __init__(self, data, offset=0):
        self.status_code = 206 if offset else 200
        self.headers = {"Content-Length": str(len(data) - offset)}
        if offset:
            self.headers["Content-Range"] = f"bytes {offset}-{len(data)-1}/{len(data)}"
        self.data = data[offset:]

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def raise_for_status(self):
        pass

    def iter_content(self, size):
        yield self.data[:3]
        yield self.data[3:]


class Setup(Isolated):
    url = "/api/writer/setup"

    def setUp(self):
        super().setUp()
        self.swap(config, "LLM_BASE_URL", "")
        self.swap(s, "_installer", WriterInstaller())
        self.swap(s, "_writer", threading.Lock())
        self.swap(setup, "supported", lambda: True)
        self.dest = self.root / "writer"
        self.swap(setup, "DEST", self.dest)
        self.swap(writer, "DEST", self.dest)
        self.model = b"example-model-only"
        self.swap(setup, "MODEL_SIZE", len(self.model))
        self.swap(setup, "MODEL_SHA", digest(self.model))
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w") as file:
            file.writestr("bin/llama-server.exe", b"non-executable-fixture")
            file.writestr("bin/lib.dll", b"fake")
            file.writestr("bin/unwanted.exe", b"ignore")
        self.binary = archive.getvalue()
        self.swap(setup, "PACKAGES", {"cpu": (digest(self.binary), len(self.binary))})
        self.calls = []
        self.swap(setup.requests, "get", self.get)
        env = patch.dict(os.environ, TSSL_WRITER="auto", TSSL_WRITER_ENGINE="auto")
        env.start()
        self.addCleanup(env.stop)

    def get(self, url, headers, **kw):
        self.calls.append((url, headers))
        payload = self.binary if url.endswith(".zip") else self.model
        start = int(headers["Range"][6:-1]) if "Range" in headers else 0
        return Download(payload, start)

    def action(self, action="install"):
        return self.api.post(self.url, json={"action": action})

    def result(self):
        deadline = time.monotonic()+5
        while time.monotonic() < deadline:
            state = self.api.get(self.url).json()
            if state["status"] not in ("running", "stopping"):
                return state
            time.sleep(.01)
        self.fail("installer timeout")

    def test_empty_install_and_no_second_download(self):
        before = self.api.get("/api/capabilities").json()["writer_setup"]
        self.assertFalse(before["installed"])
        self.assertFalse(self.dest.exists())
        self.assertFalse(self.calls)
        self.assertEqual(self.action().status_code, 200)
        self.assertEqual(self.result()["status"], "done")
        self.assertTrue(self.result()["installed"])
        self.assertEqual(writer.provider(), "local")
        self.assertEqual((self.dest / setup.MODEL).read_bytes(), self.model)
        self.assertFalse(list(self.dest.rglob("unwanted.exe")))
        self.assertTrue(self.action().json()["installed"])
        self.assertEqual(len(self.calls), 2)
        self.assertFalse(s._jobs)

    def test_pause_refresh_then_resume_partial_model(self):
        first = threading.Event()
        allow = threading.Event()
        original = self.get

        def block(url, **kwargs):
            response = original(url, **kwargs)
            if not url.endswith(".zip") and not first.is_set():
                chunks = response.iter_content

                def wait(size):
                    it = chunks(size)
                    yield next(it)
                    first.set()
                    allow.wait(4)
                    yield next(it)
                response.iter_content = wait
            return response

        self.swap(setup.requests, "get", block)
        try:
            self.action()
            self.assertTrue(first.wait(4))
            self.assertEqual(self.api.get(self.url).json()["received"], len(self.binary)+3)
            self.assertEqual(self.action().json()["status"], "running")
            self.assertEqual(self.api.post("/api/story/generate",
                json={"outline":"test","auto_plan":True}).status_code, 400)
            self.assertFalse(s._jobs)
            self.assertEqual(self.action("pause").json()["status"], "stopping")
        finally:
            allow.set()
        self.assertEqual(self.result()["status"], "paused")
        # A small body can finish writing its last chunk just before cancellation.
        part = self.dest / (setup.MODEL + ".part")
        self.assertTrue(part.exists())
        self.assertFalse((self.dest/setup.MODEL).exists())
        part.write_bytes(self.model[:3])
        self.swap(s, "_installer", WriterInstaller())
        self.assertEqual(self.api.get(self.url).json()["remaining"], len(self.model)-3)
        self.action()
        self.assertEqual(self.result()["status"], "done")
        self.assertEqual(self.calls[-1][1]["Range"], "bytes=3-")
        self.assertEqual(len(self.calls), 3)

    def test_corrupt_partial_never_used_or_retried_forever(self):
        self.dest.mkdir()
        part = self.dest / (setup.MODEL + ".part")
        part.write_bytes(b"x"*len(self.model))
        self.action()
        failed = self.result()
        self.assertEqual(failed["status"], "failed")
        self.assertIn("SHA-256", failed["message"])
        self.assertFalse(failed["installed"])
        self.assertEqual(len(list(self.dest.glob("*.invalid-*"))), 1)
        self.action()
        self.assertEqual(self.result()["status"], "done")

    def test_copied_invalid_model_cannot_enable_new_engine(self):
        self.dest.mkdir()
        model = self.dest / setup.MODEL
        model.write_bytes(b"x"*len(self.model))
        self.action()
        result = self.result()
        self.assertEqual(result["status"], "failed")
        self.assertFalse(result["installed"])
        self.assertEqual(model.read_bytes(), b"x"*len(self.model))
        self.assertFalse(self.calls)
        self.assertFalse(list(self.dest.rglob("llama-server.exe")))
        model.write_bytes(self.model)
        self.action()
        self.assertEqual(self.result()["status"], "done")
        self.assertEqual(len(self.calls), 1)

    def test_explicit_action_and_respect_existing_settings(self):
        self.assertEqual(self.action("execute").status_code, 422)
        self.assertEqual(self.api.post(self.url,json={"action":"install"},
                         headers={"Origin":"https://another.invalid"}).status_code,403)
        self.swap(config,"LLM_BASE_URL","http://external.invalid/v1")
        self.assertEqual(self.action().status_code,409)
        self.assertEqual(writer.provider(),"external")
        self.swap(config,"LLM_BASE_URL","")
        self.swap(setup,"supported",lambda:False)
        self.assertEqual(self.action().status_code,409)
        self.assertFalse(self.calls)

    def test_writer_and_video_mutual_exclusion(self):
        with s._writer:
            self.assertEqual(self.action().status_code,409)
        s.watchdog.job_started()
        try:
            self.assertEqual(self.action().status_code,409)
        finally:
            s.watchdog.job_finished()
        self.assertFalse(self.calls)
