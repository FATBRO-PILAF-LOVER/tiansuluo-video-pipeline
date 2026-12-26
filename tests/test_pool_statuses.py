"""Read-only AutoDL dashboard probes. Local doubles only, never use account settings."""
import threading
from types import SimpleNamespace
from unittest.mock import Mock, patch

from tests.support import Isolated, cloud, requests


class PoolStatuses(Isolated):
    def test_empty_and_single_do_not_start_workers(self):
        client = SimpleNamespace(get_status=Mock(return_value="running"))
        with patch.object(cloud, "ThreadPoolExecutor", side_effect=AssertionError()):
            self.assertEqual(cloud.pool_statuses(client, []), [])
            self.assertEqual(cloud.pool_statuses(client, [{"uuid": "only"}]), ["running"])
            client.get_status.assert_called_once_with("only")
            client.get_status.side_effect = requests.Timeout("private details")
            self.assertEqual(cloud.pool_statuses(client, [{"uuid": "timeout"}]), ["unknown"])

    def test_independent_sessions_are_bounded_closed_and_ordered(self):
        client = cloud.AutoDLClient(token="offline")
        self.addCleanup(client.session.close)
        values = ["running", "booting", requests.Timeout(), None, "shutdown", {"private": "data"},
                  "starting", "stopped", "shutdown_by_starting_error", "  "]
        pool = [{"uuid": str(i)} for i in range(len(values))]
        reads, closed = [], []
        lock = threading.Lock()
        entered = threading.Barrier(3, timeout=5)

        def get(session, url, *, params, timeout, allow_redirects):
            index = int(params["instance_uuid"])
            with lock:
                reads.append((index, session, threading.get_ident(), url, allow_redirects))
            if index < 3:
                entered.wait()
            if isinstance(values[index], Exception):
                raise values[index]
            return SimpleNamespace(json=lambda: {"code": "Success", "data": values[index]})

        close = requests.Session.close
        def record_close(session):
            with lock:
                closed.append((session, threading.get_ident()))
            close(session)

        with patch.object(requests.Session, "get", get), patch.object(requests.Session, "close", record_close):
            states = cloud.pool_statuses(client, pool)
        self.assertFalse(entered.broken)
        self.assertEqual(states, ["running", "booting", "unknown", "unknown", "shutdown", "unknown",
                                  "starting", "stopped", "shutdown_by_starting_error", "unknown"])
        self.assertEqual(sorted(i for i, *_ in reads), list(range(len(values))))
        self.assertEqual(len({thread for _, _, thread, *_ in reads}), 3)
        self.assertEqual(len({session for _, session, *_ in reads}), 3)
        self.assertEqual(len(closed), 3)
        self.assertEqual(set(closed), {(session, thread) for _, session, thread, *_ in reads})
        for _, session, _, url, redirects in reads:
            self.assertIsNot(session, client.session)
            self.assertEqual(session.headers["Authorization"], "offline")
            self.assertTrue(url.endswith("/pro/status"))
            self.assertFalse(redirects)

    def test_custom_reader_and_client_overrides_are_preserved(self):
        pool = [{"uuid": "a"}, {"uuid": "b"}]
        client = cloud.AutoDLClient(token="offline")
        self.addCleanup(client.session.close)
        for reader in (client, SimpleNamespace()):
            reader.get_status = Mock(side_effect=lambda uid: {"a": "running", "b": "stopped"}[uid])
            self.assertEqual(cloud.pool_statuses(reader, pool), ["running", "stopped"])
            self.assertEqual(reader.get_status.call_count, 2)

    def test_no_transport_substitution_or_retry_if_workers_unavailable(self):
        pool = [{"uuid": "a"}, {"uuid": "b"}]
        client = cloud.AutoDLClient(token="offline")
        self.addCleanup(client.session.close)
        with patch.object(cloud, "ThreadPoolExecutor", side_effect=RuntimeError("no threads")) as workers:
            with patch.object(client.session, "get", return_value=SimpleNamespace(
                    json=lambda: {"code": "Success", "data": "running"})) as get:
                self.assertEqual(cloud.pool_statuses(client, pool), ["running", "running"])
                self.assertEqual(get.call_count, 2)
                workers.assert_not_called()
            self.assertEqual(cloud.pool_statuses(client, pool), ["unknown", "unknown"])
            workers.assert_called_once()
