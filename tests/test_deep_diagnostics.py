import unittest
from types import SimpleNamespace
from unittest.mock import patch

import httpx
from fastapi import FastAPI

from ops_agent import deep_diagnostics as deep


class DeepTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        app = FastAPI()
        app.include_router(deep.router)
        self.url = "/api/hosts/lab/deep/"
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                       base_url="http://localhost", headers={"origin": "http://localhost"})
        self.addAsyncCleanup(self.client.aclose)
        self.pool = self.enter_patch("SSHConnectionPool").return_value
        self.audit = self.enter_patch("write_audit_log")
        self.cfg = SimpleNamespace(host_id="lab", hostname="test.invalid", port=22, user="ops")
        self.enter_patch("target").return_value = self.cfg
        self.tools = ["apt-get", "timeout", "awk", "sudo"]
        self.pool.exec_command.side_effect = self.probe

    def enter_patch(self, name):
        p = patch.object(deep, name)
        self.addCleanup(p.stop)
        return p.start()

    def probe(self, cfg, cmd, **kwargs):
        if cmd == deep.CHECK:
            return dict(ok=True, stdout="\n".join(["probe", *self.tools, "done"]))
        self.assertEqual(cmd, deep.hardware.PROBE_COMMAND)
        return dict(ok=True, stdout="opspilot-1\ndisk sda 12 0 live\nhealth PASSED\nend 0")

    async def preview(self):
        r = await self.client.post(self.url + "plan")
        self.assertEqual(r.status_code, 200)
        self.pool.install_once.assert_not_called()
        return r.json()

    async def decide(self, token, approved=True):
        return await self.client.post(self.url + "decision", json=dict(token=token, approved=approved))

    async def test_approve_recheck_and_replay(self):
        plan = await self.preview()
        self.assertEqual(plan["packages"], ["smartmontools"])
        self.assertTrue(plan["command"].startswith("sudo -n "))
        def install(cfg, cmd):
            self.tools.append("smartctl")
            return dict(ok=True, exit_code=0)
        self.pool.install_once.side_effect = install
        result = (await self.decide(plan["token"])).json()
        self.assertTrue(result["installed"])
        self.assertTrue(result["report"]["snapshot"]["disks"][0]["passed"])
        self.assertEqual((await self.decide(plan["token"])).status_code, 409)
        self.pool.install_once.assert_called_once_with(self.cfg, plan["command"])

    async def test_denied_expired_or_changed(self):
        token = (await self.preview())["token"]
        self.assertTrue((await self.decide(token, False)).json()["cancelled"])
        self.assertEqual((await self.decide(token)).status_code, 409)
        token = (await self.preview())["token"]
        deep._pending[token] = (0, deep._pending[token][1])
        self.assertEqual((await self.decide(token)).status_code, 409)
        token = (await self.preview())["token"]
        self.cfg.hostname = "changed.invalid"
        self.assertEqual((await self.decide(token)).status_code, 409)
        self.pool.install_once.assert_not_called()

    async def test_failure_rechecks_without_retry(self):
        self.tools = ["dnf", "root"]
        plan = await self.preview()
        self.assertEqual(plan["command"], "dnf -y install smartmontools coreutils gawk")
        self.pool.install_once.return_value = dict(ok=False)
        result = (await self.decide(plan["token"])).json()
        self.assertFalse(result["installed"])
        self.assertIn("snapshot", result["report"])
        self.pool.install_once.assert_called_once()

    async def test_no_install(self):
        self.tools = []
        self.assertIn("reason", await self.preview())
        self.tools = ["smartctl", "timeout", "awk"]
        result = await self.preview()
        self.assertNotIn("token", result)
        self.assertIn("report", result)

    async def test_dashboard_read_only(self):
        res = await self.client.post("/api/hosts/lab/hardware")
        self.assertTrue(res.json()["snapshot"]["disks"][0]["passed"])
        self.pool.exec_command.assert_called_once()
        self.pool.install_once.assert_not_called()
        self.pool.close_all.assert_called_once()

    async def test_cross_origin_blocked(self):
        r = await self.client.post(self.url + "plan", headers={"origin": "https://other.invalid"})
        self.assertEqual(r.status_code, 403)
        self.pool.exec_command.assert_not_called()
