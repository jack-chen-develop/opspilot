"""登录限流与会话管理测试：按 IP 分桶限流、成功清零、过期会话优先清理、密码缓存。"""

import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from starlette.requests import Request

from ops_agent import access

PASSWORD = b"demo" * 8  # 满足 16 字符下限的测试密码


def make_request(ip: str, body: bytes = b"wrong", headers: dict | None = None) -> Request:
    """构造带指定直连 IP 的最小 starlette POST 请求。"""
    raw_headers = [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()]
    raw_headers.append((b"host", b"localhost:8000"))
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/api/login",
        "raw_path": b"/api/login",
        "query_string": b"",
        "root_path": "",
        "headers": raw_headers,
        "client": (ip, 1234),
        "server": ("localhost", 8000),
    }

    async def receive():
        return {"type": "http.request", "body": body, "more_body": False}

    return Request(scope, receive)


class LoginRateLimitTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        for item in (
            patch.dict(os.environ, OPSPILOT_ADMIN_PASSWORD=PASSWORD.decode(),
                       OPSPILOT_TRUST_PROXY="", OPSPILOT_PUBLIC_ORIGIN=""),
            patch.object(access, "sessions", {}),
            patch.object(access, "failures", {}),
            patch.object(access, "all_failures", access.deque()),
        ):
            item.start()
            self.addCleanup(item.stop)

    async def _post(self, ip: str, body: bytes = b"wrong", headers: dict | None = None):
        return await access.login(make_request(ip, body, headers))

    async def test_ip_lockout_is_per_client(self):
        for _ in range(10):
            self.assertEqual((await self._post("10.0.0.1")).status_code, 401)
        # IP A 连续失败 10 次后被 429 锁定
        self.assertEqual((await self._post("10.0.0.1")).status_code, 429)
        # IP B 不受 IP A 影响，仍可正常登录
        ok = await self._post("10.0.0.2", body=PASSWORD)
        self.assertEqual(ok.status_code, 200)

    async def test_lockout_recovers_after_window(self):
        for _ in range(10):
            await self._post("10.0.0.1")
        self.assertEqual((await self._post("10.0.0.1")).status_code, 429)
        # 时间前进 60 秒：窗口过期，IP A 恢复（普通失败而非 429）
        fake_now = time.monotonic() + 61
        with patch.object(access.time, "monotonic", return_value=fake_now):
            recovered = await self._post("10.0.0.1")
        self.assertEqual(recovered.status_code, 401)

    async def test_successful_login_clears_failures(self):
        for _ in range(9):
            await self._post("10.0.0.1")
        # 登录成功清零该来源的失败计数
        self.assertEqual((await self._post("10.0.0.1", body=PASSWORD)).status_code, 200)
        # 若计数未清零，此时再失败会累计到 10 次并触发 429；清零后只是普通失败
        self.assertEqual((await self._post("10.0.0.1")).status_code, 401)
        self.assertEqual((await self._post("10.0.0.1")).status_code, 401)

    async def test_expired_sessions_evicted_before_valid_ones(self):
        now = time.monotonic()
        # 填满容量：16 个已过期 + 16 个有效
        for i in range(16):
            access.sessions[f"expired-{i}"] = (now - 1, "localhost:8000")
        for i in range(16):
            access.sessions[f"live-{i}"] = (now + 3600, "localhost:8000")
        response = await self._post("10.0.0.9", body=PASSWORD)
        self.assertEqual(response.status_code, 200)
        # 过期会话全部被清理，有效会话一个不丢，新会话成功加入
        self.assertFalse(any(k.startswith("expired-") for k in access.sessions))
        self.assertTrue(all(f"live-{i}" in access.sessions for i in range(16)))
        self.assertEqual(len(access.sessions), 17)

    async def test_capacity_evicts_oldest_when_nothing_expired(self):
        now = time.monotonic()
        for i in range(access.MAX_SESSIONS):
            access.sessions[f"s-{i}"] = (now + 3600, "localhost:8000")
        response = await self._post("10.0.0.9", body=PASSWORD)
        self.assertEqual(response.status_code, 200)
        # 满容量且无过期项时淘汰最早项，总数保持在上限
        self.assertEqual(len(access.sessions), access.MAX_SESSIONS)
        self.assertNotIn("s-0", access.sessions)
        self.assertIn(f"s-{access.MAX_SESSIONS - 1}", access.sessions)

    async def test_global_failure_cap_is_a_fallback(self):
        # 海量伪造 IP 各自失败，合计达到全局兜底上限后整体拒绝
        for i in range(15):
            for _ in range(10):
                await self._post(f"10.1.{i}.1")
        self.assertEqual((await self._post("10.9.9.9")).status_code, 429)

    async def test_xff_ignored_unless_trust_proxy_enabled(self):
        # 默认（未启用 TRUST_PROXY）：X-Forwarded-For 不参与限流键
        for _ in range(10):
            await self._post("10.0.0.1")
        self.assertEqual((await self._post("10.0.0.1")).status_code, 429)
        # 声称自己是另一个 IP 的请求仍按直连 IP 计数，不会被伪造 XFF 绕过限流
        forged = make_request("10.0.0.1", PASSWORD, {"x-forwarded-for": "10.0.0.2"})
        self.assertEqual((await access.login(forged)).status_code, 429)

        # 显式设置 OPSPILOT_TRUST_PROXY=1 后：按 XFF 首个 IP 分桶
        with patch.dict(os.environ, OPSPILOT_TRUST_PROXY="1"):
            for _ in range(10):
                req = make_request("10.0.0.2", b"wrong", {"x-forwarded-for": "7.7.7.7, 9.9.9.9"})
                self.assertEqual((await access.login(req)).status_code, 401)
            self.assertEqual((await self._post("10.0.0.2", headers={"x-forwarded-for": "7.7.7.7"})).status_code, 429)
            # 同一直连 IP、不同 XFF 的来源不受影响
            other = make_request("10.0.0.2", PASSWORD, {"x-forwarded-for": "8.8.8.8"})
            self.assertEqual((await access.login(other)).status_code, 200)
            # 无 XFF 时回退到直连 IP
            direct = make_request("10.0.0.3", PASSWORD)
            self.assertEqual((await access.login(direct)).status_code, 200)


class PasswordCacheTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.secret = Path(tmp.name) / "console.secret"
        self._write_secret("first-password-0123456789")

    def _write_secret(self, content: str) -> None:
        """写入测试密码文件并保持 0o600 权限（access 在 POSIX 上强制校验）。"""
        self.secret.write_text(content)
        os.chmod(self.secret, 0o600)

    def test_password_file_cached_until_mtime_changes(self):
        with patch.object(access, "PASSWORD_FILE", self.secret), \
             patch.dict(os.environ, OPSPILOT_ADMIN_PASSWORD=""), \
             patch.object(access, "_password_cache", None):
            stat_before = self.secret.stat()
            self.assertEqual(access.password(), "first-password-0123456789")
            # 覆盖为同长度新密码，但把 mtime 复位 → (mtime, size) 未变 → 命中缓存
            self._write_secret("second-password-012345678")
            os.utime(self.secret, ns=(stat_before.st_atime_ns, stat_before.st_mtime_ns))
            self.assertEqual(access.password(), "first-password-0123456789")
            # mtime 前进 → 自动重新读取
            os.utime(self.secret, ns=(stat_before.st_atime_ns, stat_before.st_mtime_ns + 1_000_000_000))
            self.assertEqual(access.password(), "second-password-012345678")
            # size 变化（mtime 保持新值不变位）也触发刷新
            self._write_secret("third-password-0123456789-xy")
            self.assertEqual(access.password(), "third-password-0123456789-xy")

    def test_env_password_takes_precedence_without_file_io(self):
        with patch.dict(os.environ, OPSPILOT_ADMIN_PASSWORD=PASSWORD.decode()), \
             patch.object(access, "_read_password_file") as read:
            self.assertEqual(access.password(), PASSWORD.decode())
            read.assert_not_called()
