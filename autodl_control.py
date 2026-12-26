# -*- coding: utf-8 -*-
"""AutoDL 应用实例控制 — 开关机 + 服务地址自动获取

基于 AutoDL 官方「应用实例 API」（autodl.art / codewithgpu）：
  HOST: https://www.autodl.art
  鉴权: headers = {"Authorization": "开发者Token"}

需要用户在 AutoDL 控制台 → 账号 → 设置 → 开发者Token 生成一个 token，
填入环境变量 TSSL_AUTODL_TOKEN，之后开关机/查地址全自动，
用户无需再打开网页。

参考开源方案 autodl-cli（npm），本模块是它的 Python 等价实现的最小集。
"""

from concurrent.futures import ThreadPoolExecutor
from copy import copy
import json
import math
import os
import time
import requests

API_HOST = "https://www.autodl.art"

# 从 .env 加载私密配置（token 等），不硬编码、不入库
try:
    import config  # noqa: F401  # config 导入时会自动加载 .env
except ImportError:
    pass

# 从环境变量读 token（不硬编码，避免泄露）
TOKEN = os.environ.get("TSSL_AUTODL_TOKEN", "")
INSTANCE_UUID = os.environ.get("TSSL_AUTODL_INSTANCE_UUID", "")


def max_hourly():
    value = float(os.getenv("TSSL_MAX_HOURLY_YUAN") or "4")
    if not math.isfinite(value) or value <= 0:
        raise ValueError("TSSL_MAX_HOURLY_YUAN 需要填写大于零的每小时限价")
    return value


START_FAILED = "shutdown_by_starting_error"
STOPPED = {"stopped", "shutdown"}
INACTIVE = STOPPED | {START_FAILED}


class StartupFailed(RuntimeError):
    """The provider explicitly reports shutdown following a startup error."""


class NoStock(RuntimeError):
    pass


def _probe_reason(exc):
    """Keep endpoint URLs, response bodies and credentials out of progress messages."""
    if isinstance(exc, requests.HTTPError) and exc.response is not None:
        return f"HTTP {exc.response.status_code}"
    if isinstance(exc, requests.Timeout):
        return "连接超时"
    if isinstance(exc, requests.ConnectionError):
        return "暂时无法连接"
    if isinstance(exc, ValueError):
        return "尚未返回 ComfyUI 数据"
    return "服务地址或状态暂不可用"


class AutoDLClient:
    def __init__(self, token=None):
        self.token = token or TOKEN
        if not self.token:
            raise RuntimeError(
                "缺少 AutoDL Token。请在 AutoDL 控制台 → 账号 → 设置 → 开发者Token 生成，"
                "并设置环境变量 TSSL_AUTODL_TOKEN。"
            )
        self.session = requests.Session()
        self.session.headers["Authorization"] = self.token

    def _call(self, method, path, body=None):
        url = API_HOST + path
        # 实测确认：list 用 POST(json body)，status/snapshot 用 GET(query params)
        if method == "GET":
            r = self.session.get(url, params=body, timeout=30, allow_redirects=False)
        else:
            r = self.session.post(url, json=body, timeout=30, allow_redirects=False)
        data = r.json()
        if data.get("code") != "Success":
            code = data.get("code")
            if code == "AuthorizeFailed":
                raise RuntimeError("AutoDL 鉴权失败，请检查 Token")
            message = str(data.get("msg") or "")[:200]
            if path.endswith("/power_on") and any(x in message.lower() for x in
                    ("暂无库存", "库存不足", "无卡可用", "暂无可用算力", "无可用算力", "算力不足", "暂无可用gpu", "out of stock", "暂时无卡", "无库存")):
                raise NoStock(message)
            raise RuntimeError(f"AutoDL 请求失败 [{code}] {message}")
        return data.get("data")

    # ---------- 实例管理 ----------
    def balance(self):
        """Account balance in yuan, no key or service address in responses."""
        r = self.session.post("https://api.autodl.com/api/v1/dev/wallet/balance",
                              timeout=12, allow_redirects=False)
        r.raise_for_status()
        obj = r.json()
        if obj.get("code") != "Success":
            raise RuntimeError("无法确认账户余额")
        return int(obj["data"]["assets"])/1000

    def hourly(self, uid):
        price = int(self.get_snapshot(uid).get("payg_price") or 0)
        if price <= 0:
            raise RuntimeError("无法确认按量计费价格，未启动")
        return price/1000

    def list_instances(self, page_index=1, page_size=10):
        """列出所有应用实例。"""
        return self._call("POST", "/api/v1/adl_dev/dev/instance/pro/list",
                          {"page_index": page_index, "page_size": page_size})

    def get_status(self, instance_uuid):
        """查实例状态：running / stopped / ...（返回字符串）"""
        return self._call("GET", "/api/v1/adl_dev/dev/instance/pro/status",
                          {"instance_uuid": instance_uuid})

    def get_snapshot(self, instance_uuid):
        """查实例详情，含 service_6006_domain（ComfyUI 地址）。"""
        return self._call("GET", "/api/v1/adl_dev/dev/instance/pro/snapshot",
                          {"instance_uuid": instance_uuid})

    def power_on(self, instance_uuid, wait_ready=True, timeout=300):
        """开机（有卡模式），可选等待就绪并返回服务地址。"""
        self._call("POST", "/api/v1/adl_dev/dev/instance/pro/power_on",
                   {"instance_uuid": instance_uuid, "payload": "gpu"})
        if wait_ready:
            return self.wait_ready(instance_uuid, timeout)
        return None

    def power_off(self, instance_uuid):
        """关机。"""
        return self._call("POST", "/api/v1/adl_dev/dev/instance/pro/power_off",
                          {"instance_uuid": instance_uuid})

    def probe(self, instance_uuid):
        """业务请求独立鉴权，绝不带 AutoDL 管理令牌。"""
        url = self.get_comfyui_url(instance_uuid)
        headers = {"Authorization": f"Bearer {config.COMFYUI_TOKEN}"} if config.COMFYUI_TOKEN else {}
        r = requests.get(url + "/system_stats", headers=headers, timeout=10, allow_redirects=False)
        r.raise_for_status()
        data = r.json()
        if not isinstance(data, dict) or not isinstance(data.get("system"), dict):
            raise ValueError("6006 未返回 ComfyUI 系统信息")
        return url

    def wait_ready(self, instance_uuid, timeout=600, interval=8, *, on_wait=None):
        """Wait for both the host and the application. Never resend a power request here."""
        started = time.monotonic()
        deadline = started + timeout
        reason = "等待开机"
        while time.monotonic() < deadline:
            state = None
            try:
                state = self.get_status(instance_uuid)
                if state == START_FAILED:
                    raise StartupFailed("平台已确认开机失败并停止，尚未提交视频。可用原分镜重连其他可用实例。")
                if state == "running":
                    return self.probe(instance_uuid)
                reason = ("平台正在分配算力" if state in ("starting", "booting") else
                          "等待平台确认开机" if state in STOPPED else "正在核对主机状态")
            except StartupFailed:
                raise
            except (requests.RequestException, RuntimeError, ValueError) as exc:
                phase = "主机已运行，等待 ComfyUI" if state == "running" else "正在核对平台状态"
                reason = f"{phase}（{_probe_reason(exc)}）"
            if on_wait:
                on_wait(f"实例 …{instance_uuid[-6:]} · {reason} · 已等 {int(time.monotonic()-started)} 秒")
            time.sleep(min(interval, max(0, deadline - time.monotonic())))
        raise TimeoutError(f"实例 …{instance_uuid[-6:]} 服务未就绪。{reason}。未换卡，请核对计费状态。")

    def resolve_instance_uuid(self):
        pool = self._get_pool()
        return next((p["uuid"] for p in pool if self.get_status(p["uuid"]) == "running"),
                    pool[0]["uuid"])

    def list_all_instances(self):
        """列出账号下所有应用实例（不分页取全）。"""
        data = self.list_instances(page_size=100)
        return data.get("list", []) if isinstance(data, dict) else []

    def get_pool(self):
        """公开接口：返回实例池（按优先级排序）。同 _get_pool。"""
        return self._get_pool()

    def _get_pool(self):
        raw = os.environ.get("TSSL_INSTANCE_POOL", "").strip()
        if raw and config.INSTANCE_POOL_ENABLED:
            pool = json.loads(raw)
            if not isinstance(pool, list) or not pool or not all(
                    isinstance(p, dict) and isinstance(p.get("uuid"), str) and p["uuid"].strip()
                    for p in pool):
                raise ValueError("实例池配置无效，已停止自动选卡")
            if len({p["uuid"] for p in pool}) != len(pool):
                raise ValueError("实例池 UUID 重复")
            return sorted(pool, key=lambda p: p.get("priority", 999))
        if INSTANCE_UUID:
            return [{"uuid": INSTANCE_UUID, "priority": 0}]
        if not config.INSTANCE_POOL_ENABLED:
            raise RuntimeError("单实例模式请设置 TSSL_AUTODL_INSTANCE_UUID")
        # Never infer ownership by probing every other application in the account.
        if not os.getenv("TSSL_AUTODL_APP_NAME") and (
                (os.getenv("TSSL_WORKFLOW") or "h3").lower() != "h3" or os.getenv("TSSL_WORKFLOW_BINDINGS")):
            raise RuntimeError("其他工作流请指定目标 AutoDL 实例或应用名")
        expected = os.getenv("TSSL_AUTODL_APP_NAME") or "MINIMAX-H3提速500高画质"
        pool = self._instances_to_pool(
            [x for x in self.list_all_instances()
             if (x.get("cg_application_info") or {}).get("application_name") == expected])
        if not pool:
            raise RuntimeError("未发现匹配的应用，请设置 TSSL_AUTODL_INSTANCE_UUID 或核对应用名称")
        return pool

    @staticmethod
    def _instances_to_pool(insts):
        """把 list_instances 返回的实例列表转成实例池（自动发现，无硬编码）。

        排序规则：
        - running 的实例排最前（优先复用，不额外触发开机）
        - 其余按创建时间升序（最早创建的当主力）
        - 每个实例附上规格/地区/应用信息，供前端展示和降级提示
        """
        pool = []
        running, stopped = [], []
        for it in insts:
            uuid_ = it.get("uuid") or it.get("instance_uuid")
            if not uuid_:
                continue
            info = it.get("cg_application_info", {}) or {}
            entry = {
                "uuid": uuid_,
                "gpu_spec": it.get("gpu_spec_uuid", ""),
                "region": it.get("region_name") or it.get("region_sign") or "",
                "priority": 0,
                "name": it.get("name", "") or info.get("application_name", ""),
                "created_at": it.get("created_at") or it.get("create_time") or "",
            }
            if it.get("status") == "running":
                running.append(entry)
            else:
                stopped.append(entry)
        # running 优先；停止的按创建时间（created_at）排序
        stopped.sort(key=lambda x: x.get("created_at", ""))
        pool = running + stopped
        # 重新编号 priority（0=最高）
        for i, p in enumerate(pool):
            p["priority"] = i
        return pool

    def pick_available_instance(self, timeout=600, *, allow_start=True, on_start=None, on_wait=None):
        """先找已可用的服务。启动结果不明或等待超时时停止，避免重复计费。"""
        pool = self.get_pool()
        states = []
        for p in pool:
            try:
                state = self.get_status(p["uuid"])
            except (requests.RequestException, RuntimeError, ValueError):
                state = "unknown"
            states.append((p, state))

        def result(p, url, owned=False):
            return {**p, "comfyui_url": url, "started_here": owned,
                    "degraded": p != pool[0]}

        for p, state in states:
            if state == "running":
                try:
                    return result(p, self.probe(p["uuid"]))
                except (ValueError, RuntimeError, requests.RequestException):
                    continue
        for p, state in states:
            if state in ("running", "starting", "booting"):
                return result(p, self.wait_ready(p["uuid"], timeout, on_wait=on_wait))
        if not allow_start:
            raise RuntimeError("没有已运行的编剧实例，请先开机或直接用原文生成")
        if any(st not in INACTIVE for _, st in states):
            raise RuntimeError("实例状态未确定，暂停开机，请先刷新状态")
        limit = max_hourly()
        excluded = False
        for p, state in states:
            if state == START_FAILED:
                continue
            uid = p["uuid"]
            if self.hourly(uid) > limit:
                excluded = True
                continue
            try:
                self.power_on(uid, wait_ready=False)
            except NoStock:
                continue
            except Exception as exc:
                if on_start:
                    on_start(uid, False)
                raise RuntimeError(f"实例 …{uid[-6:]} 开机未确认，未换卡，请核对控制台。{type(exc).__name__}") from exc
            if on_start:
                on_start(uid, True)
            return result(p, self.wait_ready(uid, timeout, on_wait=on_wait), True)
        if any(st == START_FAILED for _, st in states):
            raise StartupFailed("有实例上次开机失败，其余实例缺货或超过限价，请检查控制台。")
        if excluded:
            raise NoStock(f"限价 {limit:g} 元/小时内没有可用实例，未启用更贵的备卡")
        raise NoStock("实例池均明确返回算力或库存不足")

    def get_comfyui_url(self, instance_uuid=None):
        """开机状态下直接查当前 ComfyUI 地址（6006 端口），返回完整 https 地址。"""
        instance_uuid = instance_uuid or self.resolve_instance_uuid()
        snap = self.get_snapshot(instance_uuid)
        domain = snap.get("service_6006_domain")
        if not domain:
            raise RuntimeError("实例未开机或未返回 6006 服务地址")
        return normalize_comfyui_url(domain)


def pool_statuses(client, pool) -> list[str]:
    """Dashboard reads only. Preserve pool order and never retry an uncertain status."""
    def read(reader, entry):
        try:
            value = reader.get_status(entry["uuid"])
            return value if isinstance(value, str) and value.strip() else "unknown"
        except Exception:
            return "unknown"

    session = getattr(client, "session", None)
    separate = isinstance(session, requests.sessions.Session)
    # Preserve custom transports (including offline adapters) instead of replacing
    # their routing with a fresh network connection or sharing them across threads.
    custom = separate and (type(session) is not requests.sessions.Session
                           or any(name in vars(session) for name in ("get", "request", "send"))
                           or any(type(a) is not requests.adapters.HTTPAdapter for a in session.adapters.values()))
    if len(pool) < 2 or custom:
        return [read(client, entry) for entry in pool]

    workers = min(3, len(pool))

    def batch(start):
        entries = pool[start::workers]
        if not separate:  # Lightweight clients without a requests session.
            return [read(client, entry) for entry in entries]
        try:
            # Keep each connection on its own thread and close it after the batch.
            reader = copy(client)
            with requests.Session() as reader.session:
                reader.session.headers["Authorization"] = reader.token
                return [read(reader, entry) for entry in entries]
        except Exception:
            return ["unknown"] * len(entries)

    results = ["unknown"] * len(pool)
    try:
        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="pool-status") as executor:
            for start, states in enumerate(executor.map(batch, range(workers))):
                results[start::workers] = states
    except (RuntimeError, OSError):
        pass  # Could not start all workers. Unconfirmed rows stay unknown, never replay.
    return results


def normalize_comfyui_url(domain: str) -> str:
    """把 AutoDL 返回的 service_6006_domain 规范成完整 URL。

    平台可能返回不带协议的主机和端口。保留原有端口，缺少协议时补全 https://。
    """
    domain = (domain or "").strip()
    if not domain:
        return domain
    if not domain.startswith(("http://", "https://")):
        domain = "https://" + domain
    return domain


if __name__ == "__main__":
    # 自测：列出实例（需要 token）
    try:
        c = AutoDLClient()
        data = c.list_instances(page_size=5)
        for it in data.get("list", []):
            print(f"实例 {it['uuid']} | {it.get('name','')} | 状态 {it['status']} | GPU {it.get('gpu_spec_uuid','')}")
    except RuntimeError as e:
        print("未配置 token：", e)
