"""Budget, machine ownership and shutdown regression scenarios. No AutoDL calls."""
import time
from unittest.mock import MagicMock
from tests.support import Isolated, s, config, cloud, video, requests, patch, os


class InstancePool(Isolated):
    def setUp(self):
        super().setUp()
        self.client=cloud.AutoDLClient(token="offline")
        self.client.get_pool=MagicMock(return_value=[{"uuid":"main"},{"uuid":"backup"}])
        self.client.get_status=MagicMock(return_value="shutdown")
        self.client.hourly=MagicMock(return_value=3.2)
        self.client.power_on=MagicMock()
        self.client.wait_ready=MagicMock(return_value="https://example.invalid")

    def test_discovery_filters_other_apps_and_honors_configuration(self):
        c=cloud.AutoDLClient(token="fake")
        c.list_all_instances=lambda:[
            {"uuid":"mine","cg_application_info":{"application_name":"MINIMAX-H3提速500高画质"}},
            {"uuid":"another","status":"running","cg_application_info":{"application_name":"Other"}},
        ]
        self.assertEqual([x["uuid"] for x in c.get_pool()],["mine"])
        with patch.dict(os.environ,TSSL_INSTANCE_POOL='[{"uuid":"only"}]'):
            self.assertEqual(c.get_pool(),[{"uuid":"only"}])
        with patch.dict(os.environ,TSSL_INSTANCE_POOL='[{"uuid":"x"},{"uuid":"x"}]'):
            self.assertRaises(ValueError,c.get_pool)
        with patch.dict(os.environ,TSSL_WORKFLOW="wan22"):
            self.assertRaises(RuntimeError,c.get_pool)

    def test_price_cap_and_stock_only_failover(self):
        self.client.hourly.side_effect=[10.5,3.24]
        self.assertEqual(self.client.pick_available_instance()["uuid"],"backup")
        self.client.power_on.assert_called_once_with("backup",wait_ready=False)
        self.client.power_on.reset_mock()
        self.client.hourly.side_effect=None
        self.client.power_on.side_effect=[cloud.NoStock("库存不足"),None]
        result=self.client.pick_available_instance()
        self.assertEqual(result["uuid"],"backup")
        self.assertTrue(result["started_here"])
        self.assertEqual(self.client.power_on.call_count,2)

    def test_no_uncertain_failover_or_extra_cost(self):
        self.client.power_on.side_effect=requests.Timeout()
        recorder=MagicMock()
        with self.assertRaises(RuntimeError):self.client.pick_available_instance(on_start=recorder)
        recorder.assert_called_once_with("main",False)
        self.assertEqual(self.client.power_on.call_count,1)
        self.client.power_on.reset_mock()
        self.client.get_status.return_value="unknown"
        self.assertRaises(RuntimeError,self.client.pick_available_instance)
        self.client.power_on.assert_not_called()
        self.client.get_status.return_value="shutdown"
        with patch.dict(os.environ,TSSL_MAX_HOURLY_YUAN="2.5"):
            self.assertRaises(cloud.NoStock,self.client.pick_available_instance)
        self.client.power_on.assert_not_called()

    def test_boot_timeout_does_not_start_second_card(self):
        self.client.wait_ready.side_effect=TimeoutError("booting")
        recorder=MagicMock()
        with self.assertRaises(TimeoutError):
            self.client.pick_available_instance(on_start=recorder)
        recorder.assert_called_once_with("main",True)
        self.client.power_on.assert_called_once_with("main",wait_ready=False)

    def test_app_is_not_ready_when_host_first_runs(self):
        c = self.client
        c.get_status.side_effect = ["starting", "running", "running", "running"]
        error = requests.HTTPError("private-url", response=MagicMock(status_code=502))
        c.probe = MagicMock(side_effect=[error, ValueError("html"), "http://ready.invalid"])
        messages = []
        url = cloud.AutoDLClient.wait_ready(c, "private-target-abc123", timeout=2,
                                            interval=0, on_wait=messages.append)
        self.assertEqual(url, "http://ready.invalid")
        self.assertEqual(len(messages), 3)
        self.assertIn("分配算力", messages[0])
        self.assertIn("HTTP 502", messages[1])
        self.assertIn("ComfyUI", messages[2])
        self.assertNotIn("private", str(messages))
        c.power_on.assert_not_called()
        self.assertEqual({x.args for x in c.probe.call_args_list}, {("private-target-abc123",)})

    def test_start_error_is_terminal_and_fresh_attempt_skips_it(self):
        self.client.get_status.return_value=cloud.START_FAILED
        with self.assertRaises(cloud.StartupFailed):
            cloud.AutoDLClient.wait_ready(self.client,"main",timeout=2,interval=0)
        self.client.get_status.side_effect=[cloud.START_FAILED,"shutdown"]
        r=self.client.pick_available_instance()
        self.assertEqual(r["uuid"],"backup")
        self.client.power_on.assert_called_once_with("backup",wait_ready=False)

    def test_already_running_is_borrowed(self):
        self.client.get_status.side_effect=["stopped","running"]
        self.client.probe=MagicMock(return_value="https://example.invalid")
        r=self.client.pick_available_instance(allow_start=False)
        self.assertFalse(r["started_here"])
        self.assertEqual(r["uuid"],"backup")
        self.client.power_on.assert_not_called()


class Guard(Isolated):
    def setUp(self):
        super().setUp()
        self.w=s.watchdog
        self.cloud=MagicMock()
        self.cloud.get_status.return_value="running"
        self.remote=MagicMock()
        self.remote.queue_idle.return_value=True
        self.swap(cloud,"AutoDLClient",MagicMock(return_value=self.cloud))
        self.swap(video,"ComfyUIClient",MagicMock(return_value=self.remote))
        s._remember_start("ours",True)
        self.expire()

    def expire(self):
        self.w._last_beat=time.monotonic()-self.w.TIMEOUT-100

    def test_watchdog_never_interrupts_work(self):
        self.w.job_started()
        self.expire()
        self.w.shutdown(automatic=True)
        with self.assertRaises(ValueError):self.w.shutdown("ours")
        self.w.job_finished()
        self.w.shutdown(automatic=True)
        self.cloud.power_off.assert_not_called()
        self.expire()
        self.w.shutdown(automatic=True)
        self.cloud.power_off.assert_called_once_with("ours")
        self.w.shutdown(automatic=True)
        self.assertEqual(self.cloud.power_off.call_count,1)

    def test_manual_stale_target_and_borrowed(self):
        with self.assertRaises(ValueError):self.w.shutdown("different")
        s._owned=False
        self.w.shutdown(automatic=True)
        self.assertEqual(self.api.post("/api/instance/power_off?instance_uuid=ours").status_code,409)
        self.cloud.power_off.assert_not_called()

    def test_lost_shutdown_reply_never_reposts_or_reclaims_host(self):
        self.swap(config, "COMFYUI_BASE_URL", "")
        self.swap(cloud, "TOKEN", "offline")
        self.cloud.get_pool.return_value = [{"uuid":"ours"}]
        self.cloud.power_off.side_effect = requests.Timeout()
        self.assertEqual(self.api.post("/api/instance/power_off?instance_uuid=ours").status_code,502)
        status = self.api.get("/api/instance/status").json()
        self.assertEqual(status["status"],"shutdown_unconfirmed")
        self.assertFalse(status["owned"])
        self.expire()
        self.w.shutdown(automatic=True)
        with self.assertRaises(RuntimeError):
            s._select()
        self.cloud.get_status.return_value = "shutdown"
        self.assertFalse(self.api.get("/api/instance/status").json()["owned"])
        self.cloud.get_status.return_value = "running"
        self.w.shutdown(automatic=True)
        self.cloud.power_off.assert_called_once_with("ours")

    def test_lost_shutdown_reply_verified_by_read_only_followup(self):
        self.cloud.get_status.side_effect = ["running", requests.Timeout(), "shutdown"]
        self.cloud.power_off.side_effect = requests.Timeout()
        jid = "b"*32
        job = s._jobs[jid] = dict(instance_uuid="ours", status="done")
        with patch.object(s.time,"sleep"):
            s._shutdown_after(jid,job)
        self.assertEqual(job["power_message"],"已确认关机")
        self.cloud.power_off.assert_called_once_with("ours")
        self.assertEqual(self.cloud.get_status.call_count,3)

    def test_price_check_is_explicit_and_read_only(self):
        self.assertEqual(self.api.get("/api/instance/prices").status_code,400)
        self.swap(config, "COMFYUI_BASE_URL", "")
        self.swap(cloud, "TOKEN", "offline")
        self.cloud.get_pool.return_value = [{"uuid":"test-123456"}, {"uuid":"test-000000"}]
        self.cloud.hourly.side_effect=[3.24, 10.5]
        self.cloud.balance.return_value=6
        info=self.api.get("/api/instance/prices").json()
        self.assertEqual(info["balance"], 6)
        self.assertEqual([p["within_limit"] for p in info["prices"]], [True, False])
        self.assertNotIn("test-123456",str(info))
        self.cloud.power_on.assert_not_called()
        self.cloud.power_off.assert_not_called()

    def test_retry_with_reused_prefix_needs_no_new_submissions(self):
        base={"plans":[{"script":"existing"}],"status":"failed","failure_stage":"booting",
              "request":{"reuse_count":2},"segment_paths":["first","second"]}
        self.assertTrue(s._can_restart(base))
        self.assertFalse(s._can_restart(dict(base,segment_paths=["first","second","new"])))
        self.assertFalse(s._can_restart(dict(base,client_id="attempted")))

    def test_queue_unknown_and_paused_tasks_protected(self):
        for state in ("paused","unknown"):
            s._jobs["a"*32]={"status":state,"instance_uuid":"ours"}
            self.w.shutdown(automatic=True)
            with self.assertRaises(ValueError):self.w.shutdown("ours")
        s._jobs.clear()
        self.remote.queue_idle.return_value=False
        with self.assertRaises(ValueError):self.w.shutdown("ours")
        self.cloud.power_off.assert_not_called()

    def test_explicit_pre_submission_retry_is_restricted(self):
        safe={"plans":[{"script":"already written"}],"status":"failed","failure_stage":"booting"}
        self.assertTrue(s._can_restart(safe))
        for update in ({"startup_confirmed":False},{"submitting":True},{"status":"unknown"},
                       {"client_id":"maybe"},{"instance_uuid":"other"},{"prompt_ids":["once"]},
                       {"segment_paths":["saved"]},{"prompt_id":"known"}):
            self.assertFalse(s._can_restart(dict(safe,**update)))
