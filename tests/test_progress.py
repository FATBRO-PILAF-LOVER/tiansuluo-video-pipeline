"""Read-only updates must wake on a worker thread, without a second submission."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
import threading
from unittest.mock import Mock

from live_progress import Progress
from tests.support import Isolated, cloud, config, s


class Live(Isolated):
    def setUp(self):
        super().setUp()
        self.swap(s, "_progress", Progress())

    def test_worker_signal_and_timeout(self):
        async def run():
            progress = s._progress
            keys = ["a", "b", "c"]
            original = await progress.wait(keys, [])
            async def listen():
                return await progress.wait(keys, original, 1)
            clients = [asyncio.create_task(listen()) for _ in range(3)]
            await asyncio.sleep(0)
            self.assertEqual(len(progress._waiting), 3)
            clients[0].cancel()
            await asyncio.to_thread(progress.signal, "b")
            with self.assertRaises(asyncio.CancelledError):
                await clients[0]
            changed = await clients[1]
            self.assertEqual(changed, await clients[2])
            self.assertEqual([a != b for a, b in zip(changed, original)], [False, True, False])
            progress.signal("b", partial=True)
            self.assertEqual(changed, await progress.wait(keys, changed, .01))
            progress.signal("b")
            self.assertNotEqual(changed, await progress.wait(keys, changed, .01))
            self.assertFalse(progress._waiting)
        asyncio.run(run())

    def test_only_opaque_cursors_no_job_data(self):
        jid = "d"*32
        for ids in ("", "x", "../logs", ",".join([jid]*4)):
            self.assertEqual(self.api.get("/api/updates", params={"ids":ids}).status_code, 400)
        before = self.api.get("/api/updates", params={"ids":jid}).json()["cursor"][0]
        s._save(jid, status="writing", message="private")
        r = self.api.get("/api/updates", params={"ids":jid, "after":before})
        self.assertNotIn("private",r.text)
        self.assertNotIn(jid,r.text)
        self.assertNotEqual(before,r.json()["cursor"][0])
        start=s._jobs[jid]["stage_started_at"]
        s._save(jid, status="writing", message="still writing")
        self.assertEqual(start,s._jobs[jid]["stage_started_at"])

    def test_shared_read_keeps_fresh_power_state(self):
        self.swap(config, "COMFYUI_BASE_URL", "")
        self.swap(cloud, "TOKEN", "offline")
        s._active_instance_uuid="ours"
        entering, release=threading.Event(),threading.Event()
        def read(uid):
            entering.set()
            release.wait(3)
            return "shutdown"
        fake=Mock()
        fake.get_pool.return_value=[dict(uuid="ours")]
        fake.get_status.side_effect=read
        self.swap(s,"_get_autodl_client",lambda:fake)
        with ThreadPoolExecutor(2) as pool:
            first=pool.submit(s.instance_status)
            self.assertTrue(entering.wait(2))
            pending=next(iter(s._pool_reads.values()))
            joined=threading.Event()
            read_result=pending.result
            def observe():
                joined.set()
                return read_result()
            self.swap(pending, "result", observe)
            second=pool.submit(s.instance_status)
            self.assertTrue(joined.wait(2))
            s._owned=True
            release.set()
            self.assertTrue(first.result()["owned"])
            self.assertTrue(second.result()["owned"])
        self.assertEqual(fake.get_status.call_count,1)
        self.assertFalse(s.instance_status()["owned"])
        self.assertEqual(fake.get_status.call_count,2)
        self.assertFalse(s._pool_reads)
