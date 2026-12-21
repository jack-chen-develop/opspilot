import hmac
import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

import httpx
from fastapi import HTTPException
from pydantic import ValidationError

from ops_agent import access, api_server as api, costs, providers, storage
from ops_agent.credentials import CredentialError


class Controls(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        for item in (
            patch.object(storage, "DB_PATH", root / "test.db"),
            patch.dict(os.environ, OPSPILOT_PUBLIC_ORIGIN="", OPSPILOT_ADMIN_PASSWORD="demo"*8,
                       OPSPILOT_WEBHOOK_SECRET="test"*8, OPSPILOT_HISTORY_KEY_FILE=str(root/"test.key")),
            patch.object(access, "sessions", {}),
            patch.object(access, "seen", {}),
            patch.object(access, "alerts", access.deque()),
            patch.object(access, "failures", {}),
            patch.object(access, "all_failures", access.deque()),
        ):
            item.start()
            self.addCleanup(item.stop)
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=api.app),
                                        base_url="http://localhost:8000")
        self.addAsyncCleanup(self.client.aclose)

    async def login(self):
        result = await self.client.post("/api/login", content="demo"*8)
        self.assertEqual(result.status_code, 200)
        return result.json()["token"]

    async def test_console(self):
        self.assertEqual((await self.client.get("/api/costs")).status_code, 401)
        self.assertEqual((await self.client.post("/api/login",content="wrong")).status_code,401)
        token = await self.login()
        self.client.headers["authorization"] = "Bearer "+token
        self.assertEqual((await self.client.get("/api/costs")).status_code, 200)
        for headers in [{"origin":"https://other.invalid"},{"host":"other.invalid"}]:
            self.assertEqual((await self.client.get("/api/costs", headers=headers)).status_code,403)
        access.sessions[token] = (0,"localhost:8000")
        self.assertEqual((await self.client.get("/api/costs")).status_code,401)

    async def test_logout(self):
        token = await self.login()
        self.client.headers["authorization"] = "Bearer "+token
        self.assertEqual((await self.client.post("/api/logout")).status_code,200)
        self.assertEqual((await self.client.get("/api/costs")).status_code,401)

    async def test_login_limit(self):
        for _ in range(10):
            await self.client.post("/api/login",content="wrong")
        self.assertEqual((await self.client.post("/api/login",content="wrong")).status_code,429)

    async def test_terminal_guard(self):
        token = await self.login()
        target = AsyncMock()
        guard = access.ConsoleGuard(target)
        for origin, auth, ok in [(b"https://other.invalid",token,False),
                                 (b"http://localhost:8000","bad",False),
                                 (b"http://localhost:8000",token,True)]:
            send = AsyncMock()
            scope = dict(type="websocket", scheme="ws",path="/api/terminal/demo",
                         headers=[(b"host",b"localhost:8000"),(b"origin",origin)],
                         subprotocols=["opspilot",auth])
            await guard(scope,AsyncMock(),send)
            if ok:
                target.assert_awaited_once()
            else:
                target.assert_not_awaited()
                self.assertEqual(send.await_args.args[0]["code"],1008)

    async def test_signed_webhook(self):
        raw = b'{"alert_name":"demo","message":"fixture","sync":true}'
        stamp = str(int(time.time()))
        sig = hmac.new(b"test"*8, stamp.encode()+b"."+raw, "sha256").hexdigest()
        headers = {"content-type":"application/json","x-opspilot-timestamp":stamp,"x-opspilot-signature":sig}
        async def post(data):
            return (await self.client.post("/api/webhook/alert",content=data,headers=headers)).status_code
        with patch.object(api,"_investigate_alert",new=AsyncMock(return_value={"ok":True})) as run:
            self.assertEqual(await post(raw+b" "),401)
            self.assertEqual(await post(raw),200)
            self.assertEqual(await post(raw),409)
            access.alerts.extend([time.monotonic()]*8)
            self.assertEqual(await post(raw),429)
            run.assert_awaited_once()

    async def test_provider_binding(self):
        data = dict(id="demo",name="test",model="fake",base_url="https://example.invalid")
        cfg = providers.ProviderConfig(**data,api_key="dummy")
        with patch.object(api,"load_providers_store",return_value=NS(providers={"demo":cfg})):
            for change in [dict(base_url="https://other.invalid"),dict(api_key_env="TEST_OTHER")]:
                with self.assertRaises(HTTPException):
                    await api.api_upsert_provider(api.ProviderUpsert(**(data|change)))
        with self.assertRaises(ValidationError):
            providers.ProviderConfig(**(data|dict(base_url="http://example.invalid")))
        providers.ProviderConfig(**(data|dict(base_url="http://localhost:11434/v1")))

    async def test_limits(self):
        client = AsyncMock()
        with self.assertRaises(costs.BudgetError):
            await costs.completion(client,"fake")
        for cap in ("day_limit","month_limit","task_limit"):
            costs.policy(costs.Policy(**{cap:0}, rates={"fake":costs.Rate(input=1,output=1)}))
            with self.assertRaises(costs.BudgetError):
                await costs.completion(client,"fake")
        client.chat.completions.create.assert_not_called()

    async def test_shared_reservations(self):
        costs.policy(costs.Policy(task_limit=1,rates={"fake":costs.Rate(input=0,output=600)}))
        @costs.budget_task
        async def run():
            args = {"max_tokens":1000}
            ticket = costs.reserve("fake",args)
            costs.settle(ticket,None)
            with self.assertRaises(costs.BudgetError):
                costs.reserve("fake",args)
            costs.settle(ticket,NS(prompt_tokens=1,completion_tokens=1))
            costs.reserve("fake",args)
        await run()

    async def test_history(self):
        with storage._get_conn() as db:
            db.execute("INSERT INTO chat_sessions VALUES (?,?,?,?,?,?,?)",
                       ("old","example-title","[]","[]","{}","0","0"))
        storage.migrate_history()
        storage.migrate_history()
        self.assertEqual(storage.get_chat_session("old")["title"],"example-title")
        sid = storage.create_chat_session("mock-title")["id"]
        storage.save_chat_session(sid, llm_messages=[{"content":"dummy-message"}])
        self.assertEqual(storage.get_chat_session(sid)["llm_messages"][0]["content"],"dummy-message")
        self.assertEqual(len(storage.list_chat_sessions()),2)
        for value in (b"mock-title",b"dummy-message",b"example-title"):
            self.assertNotIn(value,storage.DB_PATH.read_bytes())
        with patch.dict(os.environ,OPSPILOT_HISTORY_KEY_FILE=str(storage.DB_PATH.with_suffix(".missing"))):
            with self.assertRaises(CredentialError):
                storage.migrate_history()

    async def test_readonly_task(self):
        from ops_agent.agent import OpsAgent, TokenUsage
        from unittest.mock import MagicMock
        agent = OpsAgent.__new__(OpsAgent)
        agent.session = AsyncMock()
        agent.session.call_tool.return_value = NS(content=[], isError=False)
        agent.verbose = agent.enable_thinking = False
        agent.store = NS(auto_compact_enabled=False)
        agent.session_usage = TokenUsage()
        agent.active_provider_id = agent.model = "demo"
        agent.messages = [{"role":"system","content":"test"}]
        agent.openai_tools = [{"function":{"name":n}} for n in ["save_runbook","check_system_health"]]
        agent.tool_descriptions = {}
        agent.client = MagicMock()
        async def chunks():
            calls = [NS(index=i,id=str(i),function=NS(name=n,arguments='{"host":"other"}'))
                     for i,n in enumerate(["save_runbook","check_system_health"])]
            yield NS(usage=None,choices=[NS(delta=NS(content="",tool_calls=calls))])
        with patch.object(costs,"completion",return_value=chunks()), patch("ops_agent.agent.write_audit_log"):
            await agent.ask("check",read_only_host="fixture",max_steps=1)
        agent.session.call_tool.assert_awaited_once_with("check_system_health",{"host":"fixture"})
