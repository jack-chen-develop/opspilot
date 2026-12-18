import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch, AsyncMock, MagicMock

from ops_agent import costs, scheduler, storage
from ops_agent.agent import OpsAgent, TokenUsage
from ops_agent.providers import ProvidersStore, ProviderConfig


class CostTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        db = patch.object(storage, "DB_PATH", Path(tmp.name) / "cost.db")
        db.start()
        self.addCleanup(db.stop)
        self.store = ProvidersStore(active_provider="a", providers={
            k: ProviderConfig(id=k, name=k, model=k, base_url="https://example.invalid", api_key="mock")
            for k in ("a", "b")
        })
        self.agent = OpsAgent.__new__(OpsAgent)
        self.agent.store = self.store
        self.agent.session = MagicMock()
        self.agent.verbose = self.agent.enable_thinking = False
        self.agent.messages = [{"role":"system","content":"sys"},{"role":"user","content":"old"}]
        self.agent.session_usage = TokenUsage()
        self.agent.active_provider_id = self.agent.model = "a"
        self.agent.openai_tools = [{"function":{"name":"list_hosts"}}]

    async def test_local_bypasses_llm_and_summary(self):
        self.store.auto_compact_threshold = 1
        with patch("ops_agent.agent.load_inventory") as inv, patch.object(scheduler.ssh_pool, "exec_command",
                return_value={"ok": True, "stdout":"0.2\n4\n82\n91%\n2/3"}):
            inv.return_value.get_host.return_value.host_id = "h"
            result = await self.agent.ask("/inspect h")
        self.assertEqual(result.usage.total_tokens, 0)
        self.assertIn("91%", result.answer)
        self.assertEqual(costs.totals()[0]["calls"], 1)
        self.assertEqual(storage.query_metric_snapshots()[0]["status"], "YELLOW")

    async def test_incomplete_probe(self):
        with patch.object(scheduler.ssh_pool, "exec_command", return_value={"ok":True,"stdout":"0"}):
            report = await scheduler.inspect_local(NS(host_id="h"))
        self.assertEqual(report.status,"RED")
        self.assertFalse(costs.totals())

    async def test_economy_scope_and_accounting(self):
        self.assertIsNone(costs.route(self.store,"list hosts"))
        costs.policy(costs.Policy(economy="b/b", rates={
            "a/a": costs.Rate(input=10,output=20), "b/b": costs.Rate(input=2,output=4)
        }))
        self.assertIsNone(costs.route(self.store,"list hosts then restart"))
        async def chunks():
            yield NS(usage=NS(prompt_tokens=100,completion_tokens=5,
                              prompt_tokens_details=NS(cached_tokens=15)),
                     choices=[NS(delta=NS(content="ok",tool_calls=None))])
        with patch("ops_agent.agent.AsyncOpenAI") as factory:
            create = AsyncMock(return_value=chunks())
            factory.return_value.__aenter__.return_value.chat.completions.create = create
            await self.agent.ask("list hosts")
            self.assertEqual(create.call_args.kwargs["model"],"b")
            self.assertEqual(len(create.call_args.kwargs["messages"]),2)
        row, = costs.totals()
        self.assertEqual((row["kind"],row["baseline"],row["prompt"],row["cached"]),("economy","a/a",100,15))
