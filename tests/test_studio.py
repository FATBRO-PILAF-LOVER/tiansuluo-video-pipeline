"""Local editing, writer fallback, and the single-user HTTP boundary."""
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import MagicMock
from urllib.parse import urlsplit
from tests.support import Isolated, sample, media, config, s, Path, patch, subprocess
import main
import start
import writer


class Studio(Isolated):
    def test_cli_preview_only_uses_the_selected_actor(self):
        ref = self.actor()
        api = self.api
        calls = []

        class Local:
            @staticmethod
            def request(method, url, json, allow_redirects, timeout):
                calls.append((method, urlsplit(url).path))
                return api.request(method, urlsplit(url).path, json=json)

        args = main.arguments(["在风里轻轻转圈", "--character", ref["folder"]])
        data = main.execute(args, Local())
        self.assertIn("白色围巾", data["script"])
        self.assertIn("<Picture 1>", data["script"])
        self.assertEqual(calls, [("GET", "/api/characters"), ("POST", "/api/prompt/preview")])
        self.assertFalse(s._jobs)

    def test_launcher_loopback_and_bounded_exit(self):
        client, runner = MagicMock(), MagicMock()
        client.get.side_effect = start.requests.ConnectionError()
        runner.started = True
        with patch.object(start, "requests", SimpleNamespace(Session=MagicMock(return_value=client),
                          ConnectionError=start.requests.ConnectionError)), \
                patch.object(start.uvicorn, "Server", return_value=runner) as made, \
                patch("builtins.print"), patch.object(start.os, "chdir"):
            client.__enter__.return_value = client
            start.launch(8011, False)
        conf = made.call_args.args[0]
        self.assertEqual((conf.host, conf.port, conf.workers), ("127.0.0.1", 8011, 1))
        self.assertEqual(conf.timeout_graceful_shutdown, 15)
        runner.run.assert_called_once()

    def test_browser_boundary(self):
        self.assertEqual(self.api.get("/", headers={"Host": "random.invalid"}).status_code, 400)
        for headers in ({"Origin": "https://other.invalid"}, {"Origin": "null"},
                        {"Sec-Fetch-Site": "cross-site"}):
            r = self.api.post("/api/characters", data={"name": "跨站"}, headers=headers)
            self.assertEqual(r.status_code, 403)
        r = self.api.post("/api/characters", data={"name": "本机"}, headers={"Origin": "http://testserver"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.headers["X-Content-Type-Options"], "nosniff")
        self.assertIn("no-store", r.headers["Cache-Control"])
        self.assertEqual(self.api.post("/api/upload", files={"file": ("a.png", b"invalid")}).status_code, 400)

    def test_soundtrack_does_not_change_cut_or_replace_original(self):
        key = "a"*32
        video = Path(config.FINAL_DIR)/"video.mp4"
        orig = sample(video, "blue", True)
        s._jobs[key] = {}
        s._save(key, status="done", output_path=str(video))
        path = f"/api/generate/{key}/soundtrack"
        url = f"/api/video/{key}"
        for bad in ("sample.txt", "image.m4a", "foo.mp3"):
            self.assertEqual(self.api.post(path, files={"file": (bad, b"no audio")}).status_code, 400)
        self.assertEqual(self.api.get(url+"?edition=unknown").status_code, 404)
        records = []
        for i, duration in enumerate((0.18, 1.1)):
            track = self.root/f"track{i}.wav"
            subprocess.run([media._ffmpeg_path(), "-nostdin", "-loglevel", "error", "-f", "lavfi",
                            "-i", f"sine=frequency=540:duration={duration}", str(track)], check=True)
            data = {"file": (track.name, track.read_bytes())}
            r = self.api.post(path, files=data)
            self.assertEqual(r.status_code, 200, r.text[:250])
            record = r.json()
            records.append(record)
            self.assertEqual(record["media"]["frames"], 12)
            self.assertTrue(record["media"]["audio"])
            self.assertAlmostEqual(record["media"]["seconds"], .5, delta=.032)
            self.assertEqual(self.api.post(path, files=data).json(), record)
            self.assertEqual(video.read_bytes(), orig)

        s._jobs.clear()
        s._restore_jobs()
        self.assertEqual(self.api.get(url).content, orig)
        self.assertEqual(s._jobs[key]["soundtracks"], records)
        for r in records:
            route = url+"?edition="+r["id"]
            self.assertEqual(self.api.get(route).content, Path(r["path"]).read_bytes())
            self.assertEqual(self.api.get(route+"&index=0").status_code, 400)
        self.assertEqual(list(Path(config.UPLOAD_DIR).iterdir()), [])

    def test_startup_fallback_only(self):
        attempts = []

        @contextmanager
        def launch(binary, _model):
            attempts.append(binary)
            if binary.name == "gpu":
                raise RuntimeError("GPU unavailable")
            yield "local", "model", "ephemeral"

        paths = [(Path(k), None) for k in ("gpu", "cpu", "unused")]
        with patch.object(writer, "_local_options", return_value=paths), patch.object(writer, "_launch", launch):
            with self.assertRaisesRegex(RuntimeError, "writing"):
                with writer.local_server() as (_, model, _):
                    self.assertEqual(model, "model")
                    raise RuntimeError("writing error")
        self.assertEqual(attempts, [Path("gpu"), Path("cpu")])
