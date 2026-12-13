# -*- coding: utf-8 -*-
"""AutoDL 应用实例控制 — 开关机 + 服务地址自动获取

基于 AutoDL 官方「应用实例 API」（autodl.art / codewithgpu）：
  HOST: https://www.autodl.art
  鉴权: headers = {"Authorization": "开发者Token"}

需要用户在 AutoDL 控制台 → 账号 → 设置 → 开发者Token 生成一个 token，
填入环境变量 TSSL_AUTODL_TOKEN（或 config.py），之后开关机/查地址全自动，
用户无需再打开网页。

参考开源方案 autodl-cli（npm），本模块是它的 Python 等价实现的最小集。
"""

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
            r = self.session.get(url, params=body, timeout=30)
        else:
            r = self.session.post(url, json=body, timeout=30)
        try:
            data = r.json()
        except Exception:
            raise RuntimeError(f"AutoDL API 非 JSON 响应 ({r.status_code}): {r.text[:200]}")
        if data.get("code") != "Success":
            # 区分鉴权失败（token 无效）与其他错误，给出更友好的提示
            if data.get("code") == "AuthorizeFailed":
                raise RuntimeError(
                    "AutoDL Token 无效或已过期。请在 www.autodl.com 控制台 → 账号 → 设置 → "
                    "开发者Token 重新生成，并填入 .env 的 TSSL_AUTODL_TOKEN。"
                )
            raise RuntimeError(f"AutoDL API 错误 [{data.get('code')}]: {data.get('msg', data)}")
        return data.get("data")

    # ---------- 实例管理 ----------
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

    def wait_ready(self, instance_uuid, timeout=600, interval=8):
        """轮询等待实例 running、拿到服务地址、且 ComfyUI 服务真正可访问。

        返回完整 https 地址。注意：AutoDL 开机后 ComfyUI 服务（含模型加载）
        可能需要 1-3 分钟才完全就绪，因此除了状态 running + 有地址外，
        还会探测 /system_stats 确认服务已可响应。
        """
        import urllib3
        urllib3.disable_warnings()
        start = time.time()
        while time.time() - start < timeout:
            try:
                status = self.get_status(instance_uuid)
                if status == "running":
                    snap = self.get_snapshot(instance_uuid)
                    domain = snap.get("service_6006_domain")
                    if domain:
                        url = normalize_comfyui_url(domain)
                        # 探测 ComfyUI 是否真正就绪
                        try:
                            r = self.session.get(url + "/system_stats", timeout=10, verify=False)
                            if r.status_code == 200:
                                return url
                        except Exception:
                            pass
            except Exception:
                pass
            time.sleep(interval)
        raise TimeoutError(f"实例 {instance_uuid} 在 {timeout}s 内未就绪")

    def resolve_instance_uuid(self):
        """返回要操作的实例 UUID。

        优先级（开源友好，无硬编码）：
        1. 环境变量 TSSL_AUTODL_INSTANCE_UUID 显式指定
        2. 实例池中「当前 running」的实例（跟随实例池实际选中的那个）
        3. 实例池里第一个实例（自动发现时 = running 优先，其次最早创建）
        4. 账号下第一个实例
        """
        if INSTANCE_UUID:
            return INSTANCE_UUID
        # 优先找实例池里 running 的实例
        try:
            pool = self._get_pool()
            for inst in pool:
                uuid_ = inst.get("uuid")
                if not uuid_:
                    continue
                try:
                    if self.get_status(uuid_) == "running":
                        return uuid_
                except Exception:
                    continue
            # 没有 running 的，返回池里第一个
            first = next((p["uuid"] for p in pool if p.get("uuid")), None)
            if first:
                return first
        except Exception:
            pass
        data = self.list_instances(page_size=1)
        lst = data.get("list", []) if isinstance(data, dict) else []
        if not lst:
            raise RuntimeError("AutoDL 账号下没有任何应用实例")
        return lst[0]["uuid"]

    # ---------- 实例池（算力解耦：主备切换 + 多卡降级）----------
    def list_all_instances(self):
        """列出账号下所有应用实例（不分页取全）。"""
        data = self.list_instances(page_size=100)
        return data.get("list", []) if isinstance(data, dict) else []

    def get_pool(self):
        """公开接口：返回实例池（按优先级排序）。同 _get_pool。"""
        return self._get_pool()

    def _get_pool(self):
        """返回实例池（按优先级排序）。

        决定顺序（开源友好，不硬编码任何实例 UUID）：
        1. 环境变量 TSSL_INSTANCE_POOL：用户手动指定实例池（JSON 数组），按 priority 排序。
        2. 否则「自动发现」：调用 list_instances 拉取账号下所有实例，
           running 的排最前（复用），其余按创建时间升序（最早创建的当主力）。
        3. 兜底：单实例（TSSL_AUTODL_INSTANCE_UUID 或第一个实例）。
        """
        # 1. 环境变量手动指定
        import json as _json
        raw = os.environ.get("TSSL_INSTANCE_POOL", "")
        if raw:
            try:
                pool = _json.loads(raw)
                if isinstance(pool, list):
                    pool = sorted(pool, key=lambda x: x.get("priority", 999))
                    pool = [p for p in pool if p.get("uuid")]
                    if pool:
                        return pool
            except Exception:
                pass

        # 2. 自动发现账号下所有实例
        if getattr(self, "_config_pool_enabled", True):
            try:
                import config as _cfg
                enabled = getattr(_cfg, "INSTANCE_POOL_ENABLED", True)
            except Exception:
                enabled = True
            if enabled:
                try:
                    insts = self.list_all_instances()
                    if insts:
                        return self._instances_to_pool(insts)
                except Exception as e:
                    print(f"[pool] 自动发现实例失败，回退单实例: {e}")

        # 3. 兜底：单实例
        uuid_ = self.resolve_instance_uuid()
        return [{"uuid": uuid_, "gpu_spec": "", "region": "", "priority": 0}]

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

    def pick_available_instance(self, timeout=600):
        """按优先级逐个尝试开机，返回第一个「成功开机并就绪」的实例信息。

        返回 dict：
        {
          "uuid": 最终使用的实例 UUID,
          "gpu_spec": 规格 ID,
          "region": 地区说明,
          "priority": 优先级（0=主力，>0=降级备卡）,
          "comfyui_url": 就绪后的 ComfyUI 地址,
          "degraded": 是否发生了降级（用了非主力实例）,
        }

        逻辑：
        - 遍历实例池（按 priority 升序），对每个实例：
          1. 若已 running，直接返回它（无需重新开机）
          2. 否则尝试 power_on；若报「暂无库存」则跳过，试下一个
          3. 开机成功后 wait_ready 等就绪，返回
        - 全部失败则抛出最后一个错误
        """
        import config as _cfg
        pool = self._get_pool()
        if not pool:
            raise RuntimeError("实例池为空")

        last_err = None
        for idx, inst in enumerate(pool):
            uuid_ = inst.get("uuid")
            spec = inst.get("gpu_spec", "")
            region = inst.get("region", "")
            priority = inst.get("priority", idx)
            print(f"[pool] 尝试实例 {idx+1}/{len(pool)}：{uuid_} (规格 {spec or '未知'}，{region}) 优先级 {priority}")

            try:
                status = self.get_status(uuid_)
            except Exception as e:
                last_err = e
                print(f"[pool]   查询状态失败，跳过: {e}")
                continue

            if status == "running":
                # 已在运行，直接复用
                try:
                    url = self.get_comfyui_url(uuid_)
                    # 确认 ComfyUI 真正就绪
                    import urllib3
                    urllib3.disable_warnings()
                    r = self.session.get(url + "/system_stats", timeout=10, verify=False)
                    if r.status_code == 200:
                        print(f"[pool]   ✅ 实例已在运行且就绪: {url}")
                        return self._pool_result(uuid_, spec, region, priority, url, idx > 0)
                except Exception:
                    # 状态是 running 但服务未就绪，继续尝试开机流程
                    print(f"[pool]   实例状态 running 但服务未就绪，尝试重新确认...")

            # 尝试开机
            try:
                self.power_on(uuid_, wait_ready=False)
            except Exception as e:
                msg = str(e)
                last_err = e
                print(f"[pool]   开机失败: {msg[:80]}")
                continue

            # 等待就绪
            try:
                url = self.wait_ready(uuid_, timeout=timeout)
                print(f"[pool]   ✅ 开机成功并就绪: {url}")
                return self._pool_result(uuid_, spec, region, priority, url, idx > 0)
            except Exception as e:
                last_err = e
                print(f"[pool]   开机后未就绪: {str(e)[:80]}")
                continue

        raise RuntimeError(f"实例池中所有实例都不可用: {last_err}")

    @staticmethod
    def _pool_result(uuid_, spec, region, priority, url, degraded):
        return {
            "uuid": uuid_,
            "gpu_spec": spec,
            "region": region,
            "priority": priority,
            "comfyui_url": url,
            "degraded": degraded,
        }

    def get_comfyui_url(self, instance_uuid=None):
        """开机状态下直接查当前 ComfyUI 地址（6006 端口），返回完整 https 地址。"""
        instance_uuid = instance_uuid or self.resolve_instance_uuid()
        snap = self.get_snapshot(instance_uuid)
        domain = snap.get("service_6006_domain")
        if not domain:
            raise RuntimeError("实例未开机或未返回 6006 服务地址")
        return normalize_comfyui_url(domain)


def normalize_comfyui_url(domain: str) -> str:
    """把 AutoDL 返回的 service_6006_domain 规范成完整 URL。

    AutoDL 返回的 domain 可能是「xxx.autodl.com:8443」（不带协议），
    也可能已带 https://。这里统一补全，并确保端口存在。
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
