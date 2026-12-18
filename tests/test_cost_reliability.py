import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from ops_agent import memory
from ops_agent.agent import _model_messages, _safe_start
from ops_agent.ssh_pool import SSHConnectionPool, _collect


class ReliabilityTests(unittest.TestCase):
    def test_no_replay(self):
        pool = SSHConnectionPool()
        client = MagicMock()
        client.exec_command.return_value = None, MagicMock(), MagicMock()
        with patch.object(pool, "_connect", return_value=client), patch(
            "ops_agent.ssh_pool._collect", side_effect=TimeoutError
        ):
            self.assertFalse(pool.exec_command(MagicMock(), "mock")["ok"])
        client.exec_command.assert_called_once()

    def test_drain(self):
        ch = MagicMock()
        ch.recv_ready.side_effect = [True, False, False]
        ch.recv_stderr_ready.side_effect = [True, False, False]
        ch.recv.return_value = b"out"
        ch.recv_stderr.return_value = b"err"
        ch.recv_exit_status.return_value = 0
        self.assertEqual(_collect(ch, 1), (0, b"out", b"err"))
        ch.close.assert_called_once()

    def test_memory(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(
            memory, "MEMORY_DIR", Path(tmp)
        ), patch.object(memory, "RUNBOOKS_PATH", Path(tmp) / "books.json"):
            for t in "abcd":
                if t == "d":
                    memory.delete_runbook("RB-002")
                memory.upsert_runbook(t, "password=hidden", "r", "x")
            self.assertEqual(len({e.id for e in memory.load_runbooks()}), 3)
            self.assertNotIn("hidden", memory.RUNBOOKS_PATH.read_text("utf8"))

    def test_replay(self):
        msgs = [{"role": "system"}, {"role": "user"}]
        for _ in range(6):
            msgs.extend([{"role": "assistant"}, {"role": "tool", "content": "x"*2997+"end"}])
        replay = _model_messages(msgs)
        self.assertEqual(_safe_start(msgs, 3), 2)
        self.assertEqual(replay[-1], msgs[-1])
        self.assertEqual(len(msgs[3]["content"]), 3000)
        self.assertTrue(replay[3]["content"].endswith("end"))
        self.assertLess(sum(len(m.get("content", "")) for m in replay), 8000)
