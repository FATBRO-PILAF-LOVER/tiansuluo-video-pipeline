"""Offline local writer lifetimes. No real engine, model, account or external API."""
from contextlib import contextmanager, nullcontext
import json
import os
from unittest.mock import Mock, patch

from tests.support import Isolated, planner
import writer


class EngineProtection(Isolated):
    def test_local_auth_and_parent_guard_both_required(self):
        for guarded, anonymous_status, reusable in (
                (False, 401, False), (True, 200, False), (True, 401, True)):
            with self.subTest(guarded=guarded, status=anonymous_status):
                fake = Mock()
                fake.poll.return_value = None
                models = Mock(status_code=200)
                models.json.return_value = {"data": [{"id": "local-writer"}]}
                with patch.object(writer.subprocess, "Popen", return_value=fake) as start, \
                        patch.object(writer, "_parent_guard", return_value=nullcontext(guarded)), \
                        patch.object(writer.requests.Session, "get", side_effect=[
                            Mock(status_code=200), models, Mock(status_code=anonymous_status)]) as get:
                    with writer._launch(self.root / "server", self.root / "model") as engine:
                        self.assertEqual(engine.protected, reusable)
                        self.assertIn("--offline", start.call_args.args[0])
                        self.assertIn("127.0.0.1", start.call_args.args[0])
                        self.assertNotIn("TSSL_AUTODL_TOKEN", start.call_args.kwargs["env"])
                        self.assertTrue(start.call_args.kwargs["env"].get("LLAMA_API_KEY"))
                        if guarded:
                            self.assertIsNone(get.call_args.kwargs["headers"]["Authorization"])
                            self.assertFalse(get.call_args.kwargs["allow_redirects"])
                fake.terminate.assert_called_once()


class WarmWriter(Isolated):
    def setUp(self):
        super().setUp()
        env = patch.dict(os.environ, TSSL_WRITER="local", TSSL_WRITER_ENGINE="cpu")
        env.start()
        self.addCleanup(env.stop)
        self.executable = self.root / "llama-server.exe"
        self.model = self.root / "test.gguf"
        self.executable.write_bytes(b"stub")
        self.model.write_bytes(b"model")
        self.swap(writer, "local_files", lambda: (self.executable, self.model))
        self.swap(writer, "_launch", self.launch)
        self.servers = []
        self.closed = []
        self.protected = True
        self.addCleanup(writer.shutdown_local)

    @contextmanager
    def launch(self, exe, model):
        process = Mock()
        process.poll.return_value = None
        number = len(self.servers)
        self.servers.append(process)
        try:
            yield writer._Engine(("http://127.0.0.1:8901/v1", "stub-model", "test"), process, self.protected)
        finally:
            self.closed.append(number)

    def write(self):
        with writer.endpoint(None) as (mode, *_):
            self.assertEqual(mode, "local")

    def test_each_draft_uses_current_cast_theme_and_duration(self):
        self.assertTrue(writer.status()["configured"])
        self.assertFalse(self.servers)
        messages = []

        def reply(*args, **kw):
            body = kw["json"]
            messages.append(json.loads(body["messages"][1]["content"]))
            fields = dict.fromkeys(planner._SINGLE_FIELDS, "test")
            fields["action"] = "action " + str(len(messages))
            response = Mock(status_code=200)
            response.json.return_value = {"choices": [{"message": {"content": json.dumps(fields)}}]}
            return response

        entry = dict(kind="char", picture=1, name="纸船", description="golden hull")
        with patch.object(writer.requests.Session, "post", side_effect=reply):
            first = planner.generate_script("向右", duration=5, entries=[entry])
            entry.update(description="teal hull")
            second = planner.generate_script("向左", duration=8, entries=[entry])
        self.assertEqual(len(self.servers), 1)
        self.assertEqual([m["story_idea"] for m in messages], ["向右", "向左"])
        self.assertIn("8s", messages[1]["delivery"])
        self.assertIn("teal hull", str(messages[1]["cast_and_location"]))
        self.assertIn("golden hull", first)
        self.assertIn("teal hull", second)
        self.assertIn("<Picture 1>", second)
        self.assertIn("action 2", second)
        self.assertNotIn("golden hull", second)
        self.assertNotIn("action 1", second)

    def test_idle_timer_and_stale_callback(self):
        self.write()
        old = writer._idle.timer
        self.assertEqual(old.interval, 90)
        os.environ["TSSL_WRITER_KEEP_ALIVE"] = "1"
        self.write()
        with patch.object(writer.threading, "current_thread", return_value=old):
            writer._expire()
        self.assertFalse(self.closed)
        writer._idle.timer.join(5)
        self.assertEqual(self.closed, [0])
        self.assertIsNone(writer._idle)

    def test_dead_server_deadline_and_model_change_invalidate(self):
        self.write()
        self.servers[0].poll.return_value = 1
        self.write()
        writer._idle.until = 0
        self.write()
        self.model.write_bytes(b"different model version")
        self.write()
        os.environ["TSSL_WRITER_GPU_LAYERS"] = "0"
        self.write()
        self.assertEqual(len(self.servers), 5)
        self.assertEqual(self.closed, [0, 1, 2, 3])

    def test_keep_alive_bounds_and_custom_engine(self):
        os.environ["TSSL_WRITER_KEEP_ALIVE"] = "9999"
        self.write()
        self.assertEqual(writer._idle.timer.interval, 120)
        for value in ("0", "-2", "invalid"):
            os.environ["TSSL_WRITER_KEEP_ALIVE"] = value
            self.write()
            self.assertIsNone(writer._idle)
        os.environ["TSSL_WRITER_KEEP_ALIVE"] = "90"
        os.environ["TSSL_WRITER_BIN"] = str(self.executable)
        self.write()
        self.assertEqual(self.closed, [0, 1, 2, 3, 4])

    def test_timer_failure_releases_after_successful_write(self):
        with patch.object(writer.threading.Timer, "start", side_effect=RuntimeError("no thread")):
            self.write()
        self.assertEqual(self.closed, [0])
        self.assertIsNone(writer._idle)

    def test_unprotected_server_and_exit_during_writing(self):
        self.protected = False
        self.write()
        self.assertEqual(self.closed, [0])
        self.protected = True
        with writer.endpoint(None):
            writer.shutdown_local()
            self.assertEqual(self.closed, [0])
        self.assertEqual(self.closed, [0, 1])
        self.assertIsNone(writer._idle)

    def test_failed_request_does_not_retry_or_keep_server(self):
        self.write()
        with patch.object(writer.requests.Session, "post", side_effect=TimeoutError()) as request:
            with self.assertRaises(TimeoutError):
                writer.complete("director", "new prompt")
            request.assert_called_once()
        self.assertEqual(len(self.servers), 1)
        self.assertEqual(self.closed, [0])
        self.assertIsNone(writer._idle)

    def test_external_endpoint_does_not_reuse_local(self):
        self.write()
        os.environ["TSSL_WRITER"] = "external"
        with writer.endpoint(None) as (provider, *_):
            self.assertEqual(provider, "external")
        self.assertEqual(self.closed, [0])
        self.assertIsNone(writer._idle)
