import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from ops_agent import mcp_server as server
from ops_agent.config import HostConfig, HostsInventory


REMOTE = {
    "diagnose_hardware": {},
    "check_system_health": {},
    "check_docker_status": {},
    "check_docker_stats": {},
    "read_docker_logs": {"container_name": "demo"},
    "list_processes": {},
    "check_listening_ports": {},
    "check_service_status": {"service_name": "demo"},
    "read_remote_log": {"log_path": "/var/log/demo.log"},
    "restart_service": {"service_name": "demo"},
    "restart_docker_container": {"container_name": "demo"},
    "run_ssh_command": {"command": "uptime", "reason": "health check"},
    "diagnose_mysql": {},
    "diagnose_redis": {},
}
LOCAL = {"list_hosts", "save_runbook", "search_runbooks", "query_metric_history"}
WRITES = {"restart_service", "restart_docker_container", "run_ssh_command", "save_runbook"}


class ToolTests(unittest.IsolatedAsyncioTestCase):
    async def test_published_annotations(self):
        tools = await server.mcp.list_tools()
        self.assertEqual({t.name for t in tools}, LOCAL | REMOTE.keys())
        for tool in tools:
            with self.subTest(tool=tool.name):
                hints = tool.annotations.model_dump(by_alias=True)
                self.assertIs(hints["readOnlyHint"], tool.name not in WRITES)
                self.assertIs(hints["destructiveHint"], tool.name in WRITES)
                self.assertIs(hints["idempotentHint"], tool.name not in WRITES)
                self.assertIs(hints["openWorldHint"], tool.name in REMOTE)

    async def test_published_input_schemas(self):
        schemas = {}
        for tool in await server.mcp.list_tools():
            fields = tool.model_dump(by_alias=True)["inputSchema"]["properties"]
            schemas[tool.name] = fields
            for key, field in fields.items():
                with self.subTest(tool=tool.name, parameter=key):
                    self.assertTrue(field.get("description"))
        self.assertEqual(schemas["list_processes"]["sort_by"]["enum"], ["cpu", "mem"])
        for name, key, maximum in [
            ("read_docker_logs", "lines", 300), ("read_remote_log", "lines", 200),
            ("list_processes", "limit", 100), ("query_metric_history", "days", 90),
        ]:
            field = schemas[name][key]
            self.assertEqual((field["minimum"], field["maximum"]), (1, maximum))

    def setUp(self):
        self._start_patch(patch.object(server, "_authorize"))
        self.host = HostConfig(
            host_id="test", hostname="test.invalid", port=22, enabled=True,
            user="tester", description="", allowed_services=["demo"],
            allowed_log_dirs=["/var/log"],
        )
        inventory = HostsInventory(default_host="test", hosts={
            "test": self.host,
            "disabled": self.host.model_copy(update={"host_id": "disabled", "enabled": False}),
        })
        self._start_patch(patch.object(server, "load_inventory", return_value=inventory))
        self.execute = self._start_patch(patch.object(server.ssh_pool, "exec_command"))
        self.execute.return_value = dict(ok=True, stdout="sample", stderr="", exit_code=0)

    def _start_patch(self, patcher):
        self.addCleanup(patcher.stop)
        return patcher.start()

    def test_remote_tools(self):
        for name, kwargs in REMOTE.items():
            with self.subTest(tool=name):
                self.execute.reset_mock()
                output = getattr(server, name)(**kwargs)
                if name == "diagnose_hardware":
                    self.assertIn("error", json.loads(output))
                else:
                    self.assertIn("sample", output)
                self.execute.assert_called_once()
                self.assertIs(self.execute.call_args.args[0], self.host)

    def test_invalid_inputs_never_reach_ssh(self):
        server.restart_service("unlisted")
        server.read_remote_log("/outside/demo.log")
        server.run_ssh_command("", "test")
        server.run_ssh_command("uptime", "   ")
        server.restart_docker_container("invalid name")
        self.execute.assert_not_called()

    def test_host_selection_fails_closed(self):
        for host in ("missing", "disabled"):
            for name, kwargs in REMOTE.items():
                with self.subTest(host=host, tool=name):
                    result = getattr(server, name)(host=host, **kwargs)
                    self.assertIn(host, result)
                    self.execute.assert_not_called()

    def test_transport_errors_are_reported(self):
        self.execute.return_value = {"ok": False, "error": "connection unavailable"}
        for name, kwargs in REMOTE.items():
            with self.subTest(tool=name):
                self.assertIn("connection unavailable", getattr(server, name)(**kwargs))

    def test_inventory_omits_credentials(self):
        self.host.password = "mock-password"
        self.host.key_path = "mock-key"
        result = server.list_hosts()
        self.assertNotIn(self.host.password, result)
        self.assertNotIn(self.host.key_path, result)

    def test_local_tools(self):
        inventory = SimpleNamespace(default_host="test", hosts={"test": self.host})
        with patch.object(server, "load_inventory", return_value=inventory):
            self.assertEqual(json.loads(server.list_hosts())["hosts"][0]["host_id"], "test")
        with patch.object(server, "_query_metric_snapshots", return_value=[{"cpu": 5}]):
            self.assertEqual(json.loads(server.query_metric_history()), [{"cpu": 5}])
        with patch.object(server, "_upsert_runbook") as save:
            save.return_value.title = "demo"
            self.assertIn("demo", server.save_runbook("demo", "slow", "load", "scale"))
            save.assert_called_once()
        with patch.object(server, "_search_runbooks") as search:
            entry = SimpleNamespace(model_dump=lambda: {"title": "demo"})
            search.return_value = [entry]
            self.assertEqual(json.loads(server.search_runbooks("demo")), [{"title": "demo"}])
        self.execute.assert_not_called()
