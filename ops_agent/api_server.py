"""
OpsPilot FastAPI 后端服务：
- 托管前端构建产物（web/dist）
- 提供 SSE 流式对话 + 实时 MCP 工具调用事件 + 交互式人工审批回调（asyncio.Future）
- 提供多主机实时指标探测、运维经验库 CRUD、操作审计日志与 Token 统计接口
"""

import asyncio
import json
import os
import re
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Request, FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from ops_agent import access
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from openai import AsyncOpenAI
from pydantic import BaseModel

from ops_agent import costs
from ops_agent.agent import OpsAgent, TokenUsage, ToolCallTrace
from ops_agent.deep_diagnostics import router as deep_router
from ops_agent.audit import read_recent_audit_logs
from ops_agent.config import PROJECT_ROOT, HostConfig, load_inventory, load_settings, save_inventory
from ops_agent.memory import delete_runbook, load_runbooks, upsert_runbook
from ops_agent.notifier import send_webhook_notification
from ops_agent.providers import ProviderConfig, load_providers_store, save_providers_store
from ops_agent.credentials import CredentialError
from ops_agent.ssh_pool import ssh_pool, verified_ssh_client
from ops_agent.storage import (
    create_chat_session,
    delete_chat_session,
    get_chat_session,
    list_chat_sessions,
    query_metric_snapshots,
    record_metric_snapshot,
    save_chat_session,
)

WEB_DIST_DIR = PROJECT_ROOT / "web" / "dist"


class ChatRequest(BaseModel):
    message: str
    session_id: str = ""


class SessionActionRequest(BaseModel):
    session_id: str = ""


class SessionCreateRequest(BaseModel):
    title: str = "New Session"


class ApprovalDecision(BaseModel):
    approved: bool


class ThinkingToggle(BaseModel):
    enabled: bool


class RunbookCreate(BaseModel):
    title: str
    host: str = "all"
    symptoms: str
    root_cause: str
    solution: str


class ProviderUpsert(BaseModel):
    id: str
    name: str
    base_url: str
    api_key: str = ""
    api_key_env: str = ""
    model: str


class ProviderPreferences(BaseModel):
    active_provider: str | None = None
    compact_provider: str | None = None
    auto_compact_enabled: bool | None = None
    auto_compact_threshold: int | None = None


class AlertWebhookPayload(BaseModel):
    alert_name: str
    message: str
    host_id: str = ""
    severity: str = "WARNING"
    notify: bool = True
    sync: bool = False


class HostUpsert(BaseModel):
    host_id: str
    hostname: str
    port: int = 22
    user: str = "root"
    key_path: str = ""
    password: str = ""
    password_env: str = ""
    description: str = ""
    allowed_log_dirs: list[str] = ["/var/log"]
    allowed_services: list[str] = ["docker", "nginx"]
    enabled: bool = True
    is_default: bool = False


class HostTestRequest(BaseModel):
    host_id: str = ""
    hostname: str
    port: int = 22
    user: str = "root"
    key_path: str = ""
    password: str = ""
    password_env: str = ""


class _WebAgentState:
    def __init__(self) -> None:
        self.agent: OpsAgent | None = None
        self.lock = asyncio.Lock()
        self.pending_approvals: dict[str, asyncio.Future[bool]] = {}
        self.active_event_queue: asyncio.Queue[dict] | None = None


state = _WebAgentState()


async def _web_approval_callback(tool_name: str, args: dict) -> bool:
    """挂起等待前端点击批准/拒绝按钮，同时通过 SSE 推送审批事件给前端。"""
    approval_id = uuid.uuid4().hex[:10]
    loop = asyncio.get_running_loop()
    fut: asyncio.Future[bool] = loop.create_future()
    state.pending_approvals[approval_id] = fut

    if state.active_event_queue is not None:
        await state.active_event_queue.put(
            {
                "type": "approval_required",
                "approval_id": approval_id,
                "tool_name": tool_name,
                "args": args,
            }
        )

    try:
        return await asyncio.wait_for(fut, timeout=180.0)
    except asyncio.TimeoutError:
        return False
    finally:
        state.pending_approvals.pop(approval_id, None)


@asynccontextmanager
async def lifespan(app: FastAPI):
    access.password()
    from ops_agent.storage import migrate_history
    migrate_history()
    agent = OpsAgent(
        approval_callback=_web_approval_callback,
        enable_thinking=False,
        verbose=False,
    )
    await agent.__aenter__()
    state.agent = agent
    try:
        yield
    finally:
        if state.agent is not None:
            await state.agent.__aexit__(None, None, None)
            state.agent = None


app = FastAPI(title="OpsPilot API", lifespan=lifespan)
app.include_router(deep_router)

@app.exception_handler(CredentialError)
async def credential_error(request, exc: CredentialError):
    return JSONResponse(status_code=503, content={"detail": "凭据不可用，请检查 OPSPILOT_KEY_FILE 及配置。"})


app.add_middleware(access.ConsoleGuard)
app.post("/api/login")(access.login)


@app.post("/api/logout")
async def logout(request: Request):
    access.sessions.pop(request.headers["authorization"][7:], None)
    return {"ok": True}


@app.exception_handler(costs.BudgetError)
async def budget_error(request, exc):
    return JSONResponse({"detail":str(exc)}, status_code=429)


@app.get("/api/info")
async def get_info():
    agent = state.agent
    inv = load_inventory()
    store = load_providers_store()
    usage = agent.session_usage if agent else None
    return {
        "active_provider": agent.active_provider_id if agent else store.active_provider,
        "model": agent.model if agent else store.get_active().model,
        "enable_thinking": agent.enable_thinking if agent else False,
        "auto_compact_enabled": store.auto_compact_enabled,
        "auto_compact_threshold": store.auto_compact_threshold,
        "message_count": len(agent.messages) if agent else 0,
        "default_host": inv.default_host,
        "enabled_hosts": [h.host_id for h in inv.enabled_hosts()],
        "total_tools": len(agent.openai_tools) if agent else 0,
        "usage": {
            "prompt_tokens": usage.prompt_tokens if usage else 0,
            "completion_tokens": usage.completion_tokens if usage else 0,
            "cached_tokens": usage.cached_tokens if usage else 0,
            "total_tokens": usage.total_tokens if usage else 0,
        },
    }


@app.get("/api/hosts")
async def get_hosts():
    inv = load_inventory()
    items = []
    for cfg in inv.hosts.values():
        items.append(
            {
                "host_id": cfg.host_id,
                "hostname": cfg.hostname,
                "port": cfg.port,
                "user": cfg.user,
                "key_path": cfg.key_path,
                "password_env": cfg.password_env,
                "has_password": bool(cfg.resolve_password()),
                "description": cfg.description,
                "enabled": cfg.enabled,
                "is_default": cfg.host_id == inv.default_host,
                "allowed_log_dirs": cfg.allowed_log_dirs,
                "allowed_services": cfg.allowed_services,
            }
        )
    return {"default_host": inv.default_host, "hosts": items}


def _same_host(body, existing):
    same = existing and (existing.hostname, existing.port, existing.user) == (
        body.hostname.strip(), body.port, body.user.strip() or "root")
    if body.password_env.strip() and (not same or existing.password_env != body.password_env.strip()):
        raise HTTPException(400, "请在本机 hosts.json 中为此主机配置密码环境变量")
    if existing and not same and existing.password and not body.password.strip():
        raise HTTPException(400, "主机地址或用户已更改，请重新输入凭据")
    return same


@app.post("/api/hosts")
async def api_upsert_host(body: HostUpsert):
    hid = re.sub(r"[^a-zA-Z0-9._-]", "-", body.host_id.strip())
    if not hid:
        raise HTTPException(status_code=400, detail="Host ID 不能为空")
    inv = load_inventory()
    existing = inv.hosts.get(hid)
    final_password = body.password.strip() if body.password.strip() else (existing.password if existing else "")

    inv.hosts[hid] = HostConfig(
        host_id=hid,
        hostname=body.hostname.strip(),
        port=max(1, min(body.port, 65535)),
        user=body.user.strip() or "root",
        key_path=body.key_path.strip(),
        password=final_password,
        password_env=body.password_env.strip(),
        description=body.description.strip(),
        allowed_log_dirs=[d.strip().rstrip("/") for d in body.allowed_log_dirs if d.strip()] or ["/var/log"],
        allowed_services=[s.strip() for s in body.allowed_services if s.strip()] or ["docker"],
        enabled=body.enabled,
    )
    if body.is_default or not inv.default_host:
        inv.default_host = hid
    save_inventory(inv)
    # 断开旧 SSH 缓存连接，确保新凭据/地址立即生效
    ssh_pool.close_host(hid)
    return {"ok": True, "host_id": hid}


@app.post("/api/hosts/test")
async def api_test_host_connection(body: HostTestRequest):
    """在保存主机前实时测试 SSH 连通性并返回延迟与远端主机名。"""
    if not body.hostname.strip():
        return {"ok": False, "error": "请填写 Hostname / IP"}

    inv = load_inventory()
    existing = inv.hosts.get(body.host_id.strip()) if body.host_id.strip() else None
    same = _same_host(body, existing)
    final_password = body.password.strip()
    if not final_password and body.password_env.strip():
        final_password = os.getenv(body.password_env.strip(), "").strip()
    if not final_password and same:
        final_password = existing.resolve_password()

    def _do_test():
        t0 = time.perf_counter()
        ssh = None
        try:
            ssh = verified_ssh_client()
            kwargs: dict = {
                "hostname": body.hostname.strip(),
                "port": max(1, min(body.port, 65535)),
                "username": body.user.strip() or "root",
                "timeout": 6,
            }
            if body.key_path.strip():
                kwargs["key_filename"] = os.path.expanduser(body.key_path.strip())
            elif final_password:
                kwargs["password"] = final_password
            else:
                kwargs["look_for_keys"] = True
            ssh.connect(**kwargs)
            _, stdout, _ = ssh.exec_command("hostname", timeout=5)
            remote_name = stdout.read().decode("utf-8", errors="replace").strip()
            ms = int((time.perf_counter() - t0) * 1000)
            return {"ok": True, "latency_ms": ms, "remote_hostname": remote_name}
        except Exception:
            return {"ok": False, "error": "SSH 连接失败，请检查主机密钥、认证信息和网络。"}
        finally:
            if ssh is not None:
                ssh.close()

    return await asyncio.to_thread(_do_test)


@app.delete("/api/hosts/{host_id}")
async def api_delete_host(host_id: str):
    inv = load_inventory()
    if host_id not in inv.hosts:
        raise HTTPException(status_code=404, detail="主机不存在")
    del inv.hosts[host_id]
    if inv.default_host == host_id:
        inv.default_host = next(iter(inv.hosts.keys()), "")
    save_inventory(inv)
    ssh_pool.close_host(host_id)
    return {"ok": True, "default_host": inv.default_host}


@app.post("/api/hosts/{host_id}/metrics")
async def probe_host_metrics(host_id: str):
    """快速实时探测单台主机核心指标（负载、内存%、磁盘%、容器数），供仪表盘卡片展示。"""
    inv = load_inventory()
    try:
        cfg = inv.get_host(host_id)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))

    cmd = (
        "echo LOAD=$(awk '{print $1}' /proc/loadavg); "
        "echo MEM=$(free -m | awk 'NR==2{printf \"%d/%d/%.1f\", $3, $2, $3*100/$2}'); "
        "echo DISK=$(df -h / | awk 'NR==2{print $3\"/\"$2\"/\"$5}'); "
        "echo UPTIME=$(uptime -p 2>/dev/null || uptime | awk -F'up ' '{print $2}' | awk -F',' '{print $1}'); "
        "if command -v docker >/dev/null 2>&1; then "
        "  echo CONTAINERS=$(docker ps -q | wc -l)/$(docker ps -aq | wc -l); "
        "else echo CONTAINERS=0/0; fi"
    )
    res = await asyncio.to_thread(ssh_pool.exec_command, cfg, cmd, 10)
    if not res.get("ok"):
        return {"host_id": host_id, "online": False, "error": res.get("error") or res.get("stderr") or "连接失败"}

    parsed: dict[str, str] = {}
    for line in res["stdout"].splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            parsed[k.strip()] = v.strip()

    mem_parts = parsed.get("MEM", "0/0/0").split("/")
    disk_parts = parsed.get("DISK", "0/0/0%").split("/")
    disk_pct = float(re.sub(r"[^0-9.]", "", disk_parts[2]) or 0) if len(disk_parts) >= 3 else 0.0
    mem_pct = float(mem_parts[2]) if len(mem_parts) >= 3 else 0.0

    result_payload = {
        "host_id": host_id,
        "online": True,
        "load_1m": parsed.get("LOAD", "0.00"),
        "mem_used_mb": int(mem_parts[0]) if mem_parts[0].isdigit() else 0,
        "mem_total_mb": int(mem_parts[1]) if len(mem_parts) > 1 and mem_parts[1].isdigit() else 0,
        "mem_percent": mem_pct,
        "disk_used": disk_parts[0] if len(disk_parts) > 0 else "-",
        "disk_total": disk_parts[1] if len(disk_parts) > 1 else "-",
        "disk_percent": disk_pct,
        "uptime": parsed.get("UPTIME", "-"),
        "containers": parsed.get("CONTAINERS", "0/0"),
    }
    try:
        record_metric_snapshot(
            host_id=host_id,
            load_1m=float(result_payload["load_1m"] or 0),
            mem_percent=mem_pct,
            disk_percent=disk_pct,
            containers=result_payload["containers"],
            status="ONLINE",
        )
    except Exception:
        pass
    return result_payload


def _load_session_into_agent(agent: OpsAgent, session_id: str) -> dict:
    """将指定会话的记忆上下文与 Token 统计加载到 Agent 中。"""
    sess = get_chat_session(session_id) if session_id else None
    if sess is None:
        created = create_chat_session()
        sess = get_chat_session(created["id"])
        assert sess is not None

    if sess["llm_messages"]:
        agent.messages = sess["llm_messages"]
    else:
        agent.reset_conversation()

    u = sess.get("usage") or {}
    agent.session_usage = TokenUsage(
        prompt_tokens=int(u.get("prompt_tokens", 0)),
        completion_tokens=int(u.get("completion_tokens", 0)),
        cached_tokens=int(u.get("cached_tokens", 0)),
    )
    return sess


@app.get("/api/sessions")
async def api_list_sessions():
    items = list_chat_sessions(limit=50)
    if not items:
        created = create_chat_session()
        items = [created]
    return {"items": items}


@app.post("/api/sessions")
async def api_create_session(body: SessionCreateRequest | None = None):
    title = (body.title.strip() if body and body.title else "") or "New Session"
    return {"session": create_chat_session(title=title)}


@app.get("/api/sessions/{session_id}")
async def api_get_session(session_id: str):
    sess = get_chat_session(session_id)
    if sess is None:
        raise HTTPException(status_code=404, detail="会话不存在")
    return {
        "id": sess["id"],
        "title": sess["title"],
        "ui_messages": sess["ui_messages"],
        "usage": sess["usage"],
        "created_at": sess["created_at"],
        "updated_at": sess["updated_at"],
    }


@app.delete("/api/sessions/{session_id}")
async def api_delete_session(session_id: str):
    if not delete_chat_session(session_id):
        raise HTTPException(status_code=404, detail="会话不存在")
    return {"ok": True}


@app.post("/api/chat/stream")
async def chat_stream(req: ChatRequest):
    agent = state.agent
    if agent is None:
        raise HTTPException(status_code=503, detail="Agent 尚未初始化")

    user_text = req.message.strip()
    if not user_text:
        raise HTTPException(status_code=400, detail="消息不能为空")

    async def event_generator():
        queue: asyncio.Queue[dict] = asyncio.Queue()

        async def run_turn():
            async with state.lock:
                state.active_event_queue = queue
                try:
                    sess = _load_session_into_agent(agent, req.session_id)
                    sid = sess["id"]
                    ui_messages: list[dict] = list(sess["ui_messages"])

                    # 首轮提问自动生成简短会话标题
                    new_title = sess["title"]
                    if new_title in {"New Session", "新会话"} or not ui_messages:
                        clean_title = user_text.replace("\n", " ").strip()
                        new_title = clean_title[:28] + ("..." if len(clean_title) > 28 else "")

                    user_ui_msg = {"id": uuid.uuid4().hex, "role": "user", "content": user_text}
                    assistant_ui_msg: dict = {
                        "id": uuid.uuid4().hex,
                        "role": "assistant",
                        "content": "",
                        "tools": [],
                    }

                    question = user_text
                    if question.startswith("/inspect"):
                        parts = question.split()
                        host = parts[1] if len(parts) > 1 else ""
                        question = await agent.get_inspection_prompt(host=host)

                    async def on_route(active_names: list[str], total_count: int):
                        assistant_ui_msg["routedTools"] = {"active": active_names, "total": total_count}
                        await queue.put({"type": "route", "active": active_names, "total": total_count})

                    async def on_token(chunk: str):
                        assistant_ui_msg["content"] += chunk
                        await queue.put({"type": "token", "content": chunk})

                    async def on_tool_start(tool_name: str, args: dict):
                        await queue.put({"type": "tool_start", "tool_name": tool_name, "args": args})

                    async def on_tool_end(trace: ToolCallTrace):
                        assistant_ui_msg["tools"].append(
                            {
                                "id": uuid.uuid4().hex[:8],
                                "tool_name": trace.tool_name,
                                "args": trace.args,
                                "status": "done" if trace.approved else "rejected",
                                "sensitive": trace.sensitive,
                                "duration_ms": trace.duration_ms,
                                "output": trace.output,
                            }
                        )
                        await queue.put(
                            {
                                "type": "tool_end",
                                "tool_name": trace.tool_name,
                                "args": trace.args,
                                "sensitive": trace.sensitive,
                                "approved": trace.approved,
                                "duration_ms": trace.duration_ms,
                                "output": trace.output,
                            }
                        )

                    result = await agent.ask(
                        question,
                        on_token=on_token,
                        on_tool_start=on_tool_start,
                        on_tool_end=on_tool_end,
                        on_route=on_route,
                    )

                    turn_usage = {
                        "prompt_tokens": result.usage.prompt_tokens,
                        "completion_tokens": result.usage.completion_tokens,
                        "cached_tokens": result.usage.cached_tokens,
                        "total_tokens": result.usage.total_tokens,
                    }
                    session_usage = {
                        "prompt_tokens": agent.session_usage.prompt_tokens,
                        "completion_tokens": agent.session_usage.completion_tokens,
                        "cached_tokens": agent.session_usage.cached_tokens,
                        "total_tokens": agent.session_usage.total_tokens,
                    }
                    assistant_ui_msg["usage"] = turn_usage
                    assistant_ui_msg["duration_ms"] = result.total_duration_ms
                    ui_messages.extend([user_ui_msg, assistant_ui_msg])

                    # 持久化会话记忆（LLM messages + 前端 UI 展示 + Token 统计）
                    save_chat_session(
                        session_id=sid,
                        title=new_title,
                        llm_messages=agent.messages,
                        ui_messages=ui_messages,
                        usage=session_usage,
                    )

                    await queue.put(
                        {
                            "type": "done",
                            "session_id": sid,
                            "title": new_title,
                            "duration_ms": result.total_duration_ms,
                            "turn_usage": turn_usage,
                            "session_usage": session_usage,
                        }
                    )
                except costs.BudgetError as exc:
                    await queue.put({"type":"error", "message":str(exc)})
                except Exception:
                    await queue.put({"type": "error", "message": "请求处理失败，请检查服务配置。"})
                finally:
                    state.active_event_queue = None
                    await queue.put({"type": "__eof__"})

        task = asyncio.create_task(run_turn())
        try:
            while True:
                item = await queue.get()
                if item.get("type") == "__eof__":
                    break
                yield f"data: {json.dumps(item, ensure_ascii=False)}\n\n"
        finally:
            if not task.done():
                task.cancel()

    return StreamingResponse(event_generator(), media_type="text/event-stream")


@app.post("/api/approval/{approval_id}")
async def submit_approval(approval_id: str, body: ApprovalDecision):
    fut = state.pending_approvals.get(approval_id)
    if fut is None or fut.done():
        raise HTTPException(status_code=404, detail="审批请求不存在或已过期")
    fut.set_result(body.approved)
    return {"ok": True, "approved": body.approved}


@app.post("/api/reset")
async def reset_chat(body: SessionActionRequest | None = None):
    if state.agent:
        state.agent.reset_conversation()
        if body and body.session_id:
            save_chat_session(
                session_id=body.session_id,
                llm_messages=state.agent.messages,
                ui_messages=[],
            )
    return {"ok": True}


@app.post("/api/compact")
async def compact_chat(body: SessionActionRequest | None = None):
    if state.agent is None:
        raise HTTPException(status_code=503, detail="Agent 尚未初始化")
    async with state.lock:
        sid = body.session_id if body else ""
        sess = _load_session_into_agent(state.agent, sid) if sid else None
        res = await state.agent.compact_context(keep_recent=4)
        if sess is not None and res.get("compacted"):
            ui_msgs = list(sess["ui_messages"])
            ui_msgs.append(
                {
                    "id": uuid.uuid4().hex,
                    "role": "system",
                    "content": f"Context compacted: {res['before_messages']} → {res['after_messages']} messages ({res.get('compact_model', '')})",
                }
            )
            save_chat_session(
                session_id=sess["id"],
                llm_messages=state.agent.messages,
                ui_messages=ui_msgs,
            )
        return res


@app.get("/api/costs")
async def get_costs():
    return {"policy": costs.policy(), "rows": costs.totals()}


@app.put("/api/costs")
async def save_costs(body: costs.Policy):
    store = load_providers_store()
    if body.economy and not any(costs.key(p) == body.economy and p.resolve_api_key()
                                for p in store.providers.values()):
        raise HTTPException(400, "请先为经济模型配置密钥")
    return costs.policy(body)


@app.get("/api/providers")
async def api_list_providers():
    store = load_providers_store()
    items = [
        {
            "id": p.id,
            "name": p.name,
            "base_url": p.base_url,
            "model": p.model,
            "api_key_env": p.api_key_env,
            "masked_api_key": p.masked_api_key(),
            "has_key": bool(p.resolve_api_key()),
        }
        for p in store.providers.values()
    ]
    return {
        "active_provider": store.active_provider,
        "compact_provider": store.compact_provider,
        "auto_compact_enabled": store.auto_compact_enabled,
        "auto_compact_threshold": store.auto_compact_threshold,
        "items": items,
    }


@app.post("/api/providers")
async def api_upsert_provider(body: ProviderUpsert):
    pid = re.sub(r"[^a-zA-Z0-9._-]", "-", body.id.strip())
    if not pid:
        raise HTTPException(status_code=400, detail="Provider ID 不能为空")
    store = load_providers_store()
    existing = store.providers.get(pid)
    from ops_agent.providers import validate_endpoint
    try:
        endpoint = validate_endpoint(body.base_url.strip())
    except ValueError as exc:
        raise HTTPException(400, "远程模型需要 HTTPS，本机模型可使用 HTTP") from exc
    same = existing and existing.base_url.rstrip("/") == endpoint.rstrip("/")
    if body.api_key_env.strip() and not any(
        p.base_url.rstrip("/") == endpoint.rstrip("/") and p.api_key_env == body.api_key_env.strip()
        for p in store.providers.values()
    ):
        raise HTTPException(400, "请在本机 providers.json 中绑定此地址的密钥环境变量")
    if existing and not same and not body.api_key.strip():
        raise HTTPException(400, "模型地址已变更，请重新输入密钥并清空旧环境变量")
    final_key = body.api_key.strip() if body.api_key.strip() else (existing.api_key if existing else "")
    store.providers[pid] = ProviderConfig(
        id=pid,
        name=body.name.strip() or pid,
        base_url=body.base_url.strip(),
        api_key=final_key,
        api_key_env=body.api_key_env.strip(),
        model=body.model.strip(),
    )
    save_providers_store(store)
    if state.agent and store.active_provider == pid:
        state.agent.reload_provider(pid)
    elif state.agent:
        state.agent.store = store
    return {"ok": True, "id": pid}


@app.delete("/api/providers/{provider_id}")
async def api_delete_provider(provider_id: str):
    store = load_providers_store()
    if provider_id not in store.providers:
        raise HTTPException(status_code=404, detail="模型配置不存在")
    if len(store.providers) <= 1:
        raise HTTPException(status_code=400, detail="至少保留一个模型配置")
    del store.providers[provider_id]
    if store.active_provider == provider_id:
        store.active_provider = next(iter(store.providers.keys()))
    if store.compact_provider == provider_id:
        store.compact_provider = store.active_provider
    save_providers_store(store)
    if state.agent:
        state.agent.reload_provider(store.active_provider)
    return {"ok": True, "active_provider": store.active_provider}


@app.post("/api/providers/preferences")
async def api_update_provider_prefs(body: ProviderPreferences):
    store = load_providers_store()
    if body.active_provider is not None:
        if body.active_provider not in store.providers:
            raise HTTPException(status_code=404, detail="目标主模型不存在")
        store.active_provider = body.active_provider
    if body.compact_provider is not None:
        if body.compact_provider and body.compact_provider not in store.providers:
            raise HTTPException(status_code=404, detail="目标压缩模型不存在")
        store.compact_provider = body.compact_provider
    if body.auto_compact_enabled is not None:
        store.auto_compact_enabled = body.auto_compact_enabled
    if body.auto_compact_threshold is not None:
        store.auto_compact_threshold = max(6, min(body.auto_compact_threshold, 60))
    save_providers_store(store)
    if state.agent:
        state.agent.reload_provider(store.active_provider)
    return {"ok": True, "active_provider": store.active_provider, "model": store.get_active().model}


@app.post("/api/providers/{provider_id}/test")
async def api_test_provider(provider_id: str):
    store = load_providers_store()
    cfg = store.providers.get(provider_id)
    if cfg is None:
        raise HTTPException(status_code=404, detail="模型配置不存在")
    api_key = cfg.resolve_api_key()
    if not api_key:
        return {"ok": False, "error": "未配置 API Key"}
    t0 = time.perf_counter()
    try:
        test_client = AsyncOpenAI(max_retries=0, api_key=api_key, base_url=cfg.base_url)
        resp = await costs.completion(test_client, costs.key(cfg),
            model=cfg.model,
            messages=[{"role": "user", "content": "Reply with OK"}],
            max_tokens=8,
            extra_body={"thinking": {"type": "disabled"}},
        )
        ms = int((time.perf_counter() - t0) * 1000)
        costs.record("test", costs.key(cfg), usage=resp.usage)
        reply = (resp.choices[0].message.content or "").strip()
        return {"ok": True, "latency_ms": ms, "reply": reply[:60]}
    except costs.BudgetError as exc:
        return {"ok": False, "error": str(exc)}
    except Exception:
        return {"ok": False, "error": "模型连接测试失败，请检查服务地址、模型名称及凭据。"}


@app.get("/api/metrics/history")
async def api_metric_history(host_id: str = "", days: int = 7):
    return {"items": query_metric_snapshots(host_id=host_id, days=days, limit=50)}


async def _investigate_alert(payload: AlertWebhookPayload) -> dict:
    """收到外部监控告警后，自动在独立会话中执行只读根因调查并推送结论。"""
    agent = state.agent
    if agent is None:
        return {"ok": False, "error": "Agent 未初始化"}

    inv = load_inventory()
    try:
        target_host = inv.get_host(payload.host_id.strip()).host_id
    except ValueError:
        return {"ok": False, "error": "未知或禁用的主机"}
    title = f"[Alert:{payload.severity}] {payload.alert_name}"[:32]
    created = create_chat_session(title=title)
    sid = created["id"]

    prompt = (
        f"收到来自监控系统的自动告警，请你立即对主机 `{target_host}` 执行只读根因排查（禁止执行任何写操作）：\n"
        f"- 告警名称：{payload.alert_name}\n"
        f"- 告警级别：{payload.severity}\n"
        f"- 告警详情：{payload.message}\n\n"
        "请先检索经验库（search_runbooks）并调用相关只读巡检/日志工具核实根因，最后按「确认现象 → 根因判断 → 建议修复命令」简洁输出。"
    )

    # 告警自动排查严格禁用敏感变更，确保无人值守绝对安全
    async with state.lock:
        old_cb = agent.approval_callback
        agent.approval_callback = lambda name, args: False
        try:
            _load_session_into_agent(agent, sid)
            result = await agent.ask(prompt, max_steps=6, read_only_host=target_host)
            usage_dict = {
                "prompt_tokens": result.usage.prompt_tokens,
                "completion_tokens": result.usage.completion_tokens,
                "cached_tokens": result.usage.cached_tokens,
                "total_tokens": result.usage.total_tokens,
            }
            ui_messages = [
                {"id": uuid.uuid4().hex, "role": "user", "content": prompt},
                {
                    "id": uuid.uuid4().hex,
                    "role": "assistant",
                    "content": result.answer,
                    "tools": [
                        {
                            "id": uuid.uuid4().hex[:8],
                            "tool_name": t.tool_name,
                            "args": t.args,
                            "status": "done" if t.approved else "rejected",
                            "sensitive": t.sensitive,
                            "duration_ms": t.duration_ms,
                            "output": t.output,
                        }
                        for t in result.tool_traces
                    ],
                    "usage": usage_dict,
                    "duration_ms": result.total_duration_ms,
                },
            ]
            save_chat_session(
                session_id=sid,
                title=title,
                llm_messages=agent.messages,
                ui_messages=ui_messages,
                usage=usage_dict,
            )
        finally:
            agent.approval_callback = old_cb

    notify_msg = "未启用推送"
    if payload.notify:
        settings = load_settings()
        icon = "🔴" if payload.severity.upper() in {"CRITICAL", "RED", "HIGH"} else "🟡"
        _, notify_msg = send_webhook_notification(
            settings,
            f"[{icon} 自动告警根因分析] {payload.alert_name} ({target_host})",
            result.answer,
        )

    return {
        "ok": True,
        "session_id": sid,
        "host_id": target_host,
        "tools_called": [t.tool_name for t in result.tool_traces],
        "rca_report": result.answer,
        "notify": notify_msg,
        "duration_ms": result.total_duration_ms,
    }


@app.post("/api/webhook/alert")
async def receive_alert_webhook(payload: AlertWebhookPayload):
    """
    接收外部监控告警（Prometheus / Uptime Kuma / 自定义脚本），自动触发 Agent 根因分析（RCA）：
    - sync=False（默认）：立即返回 200 并异步后台排查（防止监控端超时）
    - sync=True：等待排查完成后直接返回完整 RCA 报告
    """
    if payload.sync:
        return await _investigate_alert(payload)
    asyncio.create_task(_investigate_alert(payload))
    return {"ok": True, "status": "accepted", "message": "已接收告警，正在后台自动执行根因分析并写入历史会话。"}


@app.websocket("/api/terminal/{host_id}")
async def web_ssh_terminal(websocket: WebSocket, host_id: str):
    """
    原生 Web SSH 交互终端（WebSocket <-> Paramiko PTY）：
    独立 SSH 会话，支持完整 xterm-256color、Ctrl+C、vim/top、动态窗口缩放（resize_pty）。
    """
    await websocket.accept(subprotocol="opspilot")
    inv = load_inventory()
    try:
        cfg = inv.get_host(host_id)
    except ValueError as e:
        await websocket.send_text(f"\r\n\x1b[31mError: {e}\x1b[0m\r\n")
        await websocket.close()
        return

    ssh = None
    channel = None

    def _open_shell():
        kwargs: dict = {
            "hostname": cfg.hostname,
            "port": cfg.port,
            "username": cfg.user,
            "timeout": 10,
        }
        password = cfg.resolve_password()
        if cfg.key_path:
            kwargs["key_filename"] = os.path.expanduser(cfg.key_path)
        elif password:
            kwargs["password"] = password
        else:
            kwargs["look_for_keys"] = True
        ssh.connect(**kwargs)
        transport = ssh.get_transport()
        if transport is not None:
            transport.set_keepalive(30)
        ch = ssh.invoke_shell(term="xterm-256color", width=120, height=32)
        ch.settimeout(0.1)
        return ch

    try:
        await websocket.send_text(f"\x1b[90mConnecting to {cfg.user}@{cfg.hostname}:{cfg.port} ({cfg.host_id})...\x1b[0m\r\n")
        ssh = verified_ssh_client()
        channel = await asyncio.to_thread(_open_shell)
    except Exception:
        await websocket.send_text("\r\n\x1b[31mSSH connection failed. Check known_hosts, credentials and network.\x1b[0m\r\n")
        await websocket.close()
        if ssh is not None:
            ssh.close()
        return

    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()

    async def pump_ssh_to_ws():
        try:
            while not stop_event.is_set() and channel is not None and not channel.closed:
                def _read_chunk():
                    try:
                        if channel.recv_ready():
                            return channel.recv(4096)
                        if channel.exit_status_ready():
                            return None
                        time.sleep(0.02)
                        return b""
                    except Exception:
                        return None

                chunk = await loop.run_in_executor(None, _read_chunk)
                if chunk is None:
                    break
                if chunk:
                    await websocket.send_text(chunk.decode("utf-8", errors="replace"))
        except Exception:
            pass
        finally:
            stop_event.set()

    reader_task = asyncio.create_task(pump_ssh_to_ws())
    try:
        while not stop_event.is_set():
            remaining = websocket.scope["session_expiry"] - time.monotonic()
            raw = await asyncio.wait_for(websocket.receive_text(), min(900, remaining))
            if not access.valid(websocket.scope["subprotocols"][1], websocket.headers["host"]):
                await websocket.close(code=1008)
                break
            try:
                msg = json.loads(raw)
            except json.JSONDecodeError:
                if channel and not channel.closed:
                    channel.send(raw)
                continue

            mtype = msg.get("type")
            if mtype == "input" and channel and not channel.closed:
                channel.send(msg.get("data", ""))
            elif mtype == "resize" and channel and not channel.closed:
                cols = max(20, min(int(msg.get("cols", 120)), 400))
                rows = max(8, min(int(msg.get("rows", 32)), 150))
                channel.resize_pty(width=cols, height=rows)
    except asyncio.TimeoutError:
        await websocket.close(code=1008)
    except WebSocketDisconnect:
        pass
    except Exception:
        pass
    finally:
        stop_event.set()
        reader_task.cancel()
        if channel is not None:
            try:
                channel.close()
            except Exception:
                pass
        ssh.close()


@app.post("/api/settings/thinking")
async def toggle_thinking(body: ThinkingToggle):
    if state.agent:
        state.agent.enable_thinking = body.enabled
    return {"ok": True, "enable_thinking": body.enabled}


@app.get("/api/runbooks")
async def api_list_runbooks():
    return {"items": [r.model_dump() for r in load_runbooks()]}


@app.post("/api/runbooks")
async def api_create_runbook(body: RunbookCreate):
    entry = upsert_runbook(
        title=body.title,
        symptoms=body.symptoms,
        root_cause=body.root_cause,
        solution=body.solution,
        host=body.host,
    )
    return {"item": entry.model_dump()}


@app.delete("/api/runbooks/{runbook_id}")
async def api_delete_runbook(runbook_id: str):
    if not delete_runbook(runbook_id):
        raise HTTPException(status_code=404, detail="未找到该经验记录")
    return {"ok": True}


@app.get("/api/audit")
async def api_audit_logs(limit: int = 50):
    records = read_recent_audit_logs(max(1, min(limit, 200)))
    records.reverse()
    return {"items": records}


# 挂载前端构建产物（SPA）
if (WEB_DIST_DIR / "assets").exists():
    app.mount("/assets", StaticFiles(directory=WEB_DIST_DIR / "assets"), name="assets")


@app.get("/{full_path:path}")
async def serve_spa(full_path: str):
    index_file = WEB_DIST_DIR / "index.html"
    if not index_file.exists():
        return {"message": "OpsPilot API 运行中，请先在 web/ 目录下执行 npm run build 构建前端。"}
    return FileResponse(index_file)
