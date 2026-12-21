import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from ops_agent import audit, mcp_server
from ops_agent.approval import ApprovalGate, grant, KEY_ENV, SENSITIVE_TOOLS
from tests.test_mcp_tools import REMOTE


class ApprovalTests(unittest.IsolatedAsyncioTestCase):
    def test_grant_scope_and_expiry(self):
        gate = ApprovalGate("test")
        args = {"host": "demo", "service_name": "demo"}
        name = "restart_service"
        with patch("ops_agent.approval.time.time", return_value=100):
            proof = grant("test", name, args)["opsApproval"]
            self.assertFalse(gate.consume(name, dict(args, host="other"), proof))
            self.assertFalse(gate.consume("other", args, proof))
            self.assertFalse(ApprovalGate("other").consume(name, args, proof))
            self.assertTrue(gate.consume(name, args, proof))
            self.assertFalse(gate.consume(name, args, proof))
        with patch("ops_agent.approval.time.time", return_value=160):
            self.assertFalse(ApprovalGate("test").consume(name, args, proof))

    def test_direct_calls_denied_and_audited(self):
        with tempfile.TemporaryDirectory() as d, patch.object(
            audit, "AUDIT_LOG_PATH", Path(d) / "audit.jsonl"
        ), patch.object(mcp_server.ssh_pool, "exec_command") as execute:
            for name in SENSITIVE_TOOLS:
                with self.assertRaises(PermissionError):
                    getattr(mcp_server, name)(**REMOTE[name])
            execute.assert_not_called()
            logs = audit.read_recent_audit_logs()
            self.assertEqual(len(logs), 3)
            self.assertTrue(all(not row["approved"] for row in logs))
            self.assertNotIn("uptime", str(logs))
            self.assertEqual(audit.read_recent_audit_logs(0), [])

    async def test_stdio_approval_round_trip(self):
        # Isolate the child from the real inventory, SSH pool and audit file.
        code = """
from ops_agent import mcp_server as s
s.write_audit_log = lambda *a: None
s._resolve_host = lambda host: (None, 'approved fixture')
s.run_server()
"""
        params = StdioServerParameters(command=sys.executable, args=["-c", code],
                                       env={KEY_ENV: "test"})
        # stdio_client / ClientSession are anyio task-group context managers:
        # they MUST be exited in the same asyncio Task that entered them, so
        # do NOT move their teardown into addAsyncCleanup (which runs in a
        # different task and triggers anyio's "Attempted to exit cancel scope
        # in a different task" error). Nested async with inside the test body
        # keeps enter/exit in one task and still tears down deterministically
        # when an assertion fails, closing the session before the transport.
        async with stdio_client(params) as streams:
            async with ClientSession(*streams) as session:
                await session.initialize()
                for name in SENSITIVE_TOOLS:
                    args = REMOTE[name]
                    meta = grant("test", name, args)
                    result = await session.call_tool(name, args, meta=meta)
                    self.assertFalse(result.isError, result.content)
                    self.assertEqual(result.content[0].text, "approved fixture")
                    denied = await session.call_tool(name, args, meta=meta)
                    self.assertTrue(denied.isError)
