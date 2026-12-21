"""
核心 OpsAgent 模块：封装 MCP Client 会话、流式 ReAct 循环、Human-in-the-loop 审批、
上下文防膨胀裁剪以及工具调用轨迹（供自动化评测使用）。
"""

import os
import secrets
from ops_agent import costs
from ops_agent.scheduler import inspect_local, format_notification_markdown
from ops_agent.config import load_inventory
import inspect
import json
import logging
import sys
import time
from collections.abc import Awaitable, Callable
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
from typing import Any

# 屏蔽底层 HTTP 客户端的 INFO 请求日志，保持终端输出清爽
for _logger_name in ("httpx", "httpx2", "httpcore", "httpcore2", "openai"):
    logging.getLogger(_logger_name).setLevel(logging.WARNING)

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from openai import AsyncOpenAI

from ops_agent.audit import write_audit_log
from ops_agent.command_guard import validate_command
from ops_agent.config import AppSettings, load_settings
from ops_agent.providers import ProviderConfig, load_providers_store
from ops_agent.subagent import SUBAGENT_ALLOWED_TOOLS, run_parallel_host_subagents

from ops_agent.approval import KEY_ENV, SENSITIVE_TOOLS, grant

MAX_HISTORY_MESSAGES = 16
MAX_OLD_TOOL_MSG_CHARS = 350

# 零额外 LLM 成本的动态工具路由分组（只把当前问题相关的工具发给模型，大幅降低每轮输入 Token）
TOOL_ROUTE_RULES: list[tuple[tuple[str, ...], set[str]]] = [
    (
        ("经验", "历史", "之前", "排查过", "runbook", "记住", "沉淀", "保存"),
        {"search_runbooks", "save_runbook"},
    ),
    (
        ("主机", "服务器", "哪些机", "host", "清单", "默认"),
        {"list_hosts"},
    ),
    (
        ("docker", "容器", "镜像", "caddy", "mysql", "backend", "atlas", "sparkle", "502"),
        {"check_docker_status", "check_docker_stats", "read_docker_logs", "restart_docker_container"},
    ),
    (
        ("硬件", "巡检", "温度", "高温", "降频", "显存", "硬盘", "磁盘健康", "gpu", "smart", "nvme", "ssd", "hardware", "temperature", "overheat", "iowait"),
        {"diagnose_hardware", "check_system_health", "list_processes", "check_docker_stats"},
    ),
    (
        ("巡检", "健康", "内存", "磁盘", "cpu", "负载", "swap", "uptime"),
        {"check_system_health", "check_docker_status", "check_docker_stats"},
    ),
    (
        ("进程", "非docker", "非 docker", "ps", "挖矿"),
        {"list_processes", "check_system_health"},
    ),
    (
        ("端口", "监听", "port", "ss", "netstat"),
        {"check_listening_ports"},
    ),
    (
        ("服务", "systemd", "nginx", "redis", "重启"),
        {"check_service_status", "restart_service", "restart_docker_container"},
    ),
    (
        ("日志", "log", "/var/", "/etc/", "文件", "读取"),
        {"read_remote_log", "read_docker_logs"},
    ),
    (
        ("执行", "命令", "清理", "cmd", "shell", "df", "du", "prune"),
        {"run_ssh_command"},
    ),
    (
        ("趋势", "历史指标", "对比", "增长", "波动", "history", "metric"),
        {"query_metric_history"},
    ),
    (
        ("mysql", "redis", "数据库", "慢查询", "连接数", "缓存", "db", "innodb", "大key"),
        {"diagnose_mysql", "diagnose_redis", "check_docker_status"},
    ),
    (
        ("所有主机", "全部主机", "多台", "对比", "并发", "all hosts", "compare", "parallel", "subagent"),
        {"dispatch_host_subagents", "list_hosts"},
    ),
]

# 主 Agent 内置的 Coordinator 调度工具（用于并行派发多主机 Subagent）
SUBAGENT_TOOL_SCHEMA = {
    "type": "function",
    "function": {
        "name": "dispatch_host_subagents",
        "description": "并发派发多个独立子 Agent 同时巡检或对比多台主机（每个子 Agent 独立上下文，仅返回精炼摘要，省 Token 且速度快）。",
        "parameters": {
            "type": "object",
            "properties": {
                "host_ids": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "目标主机 ID 列表，留空表示全部已启用主机",
                },
                "goal": {
                    "type": "string",
                    "description": "交给每个子 Agent 的巡检或排查目标",
                },
            },
            "required": ["goal"],
        },
    },
}


def _slim_json_schema(schema: dict) -> dict:
    """移除 JSON Schema 中对模型无用的 title 等冗余元数据，直接压缩输入 Token。"""
    cleaned = {}
    for k, v in schema.items():
        if k == "title":
            continue
        if isinstance(v, dict):
            cleaned[k] = _slim_json_schema(v)
        elif isinstance(v, list):
            cleaned[k] = [_slim_json_schema(i) if isinstance(i, dict) else i for i in v]
        else:
            cleaned[k] = v
    return cleaned


@dataclass
class TokenUsage:
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cached_tokens: int = 0

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens

    def add(self, prompt: int, completion: int, cached: int = 0) -> None:
        self.prompt_tokens += prompt
        self.completion_tokens += completion
        self.cached_tokens += cached


@dataclass
class ToolCallTrace:
    tool_name: str
    args: dict
    sensitive: bool
    approved: bool
    duration_ms: int
    output: str


@dataclass
class AgentTurnResult:
    answer: str
    tool_traces: list[ToolCallTrace] = field(default_factory=list)
    total_duration_ms: int = 0
    usage: TokenUsage = field(default_factory=TokenUsage)


def default_cli_approval(tool_name: str, args: dict) -> bool:
    print("\n" + "!" * 60)
    print("⚠️  [人工审批拦截] 模型申请执行敏感变更操作！")
    print(f"    工具名称：{tool_name}")
    print(f"    传入参数：{json.dumps(args, ensure_ascii=False)}")
    print("!" * 60)
    try:
        answer = input("是否允许执行？输入 y 确认放行，其他任意键拒绝 [y/N]：").strip().lower()
    except (EOFError, KeyboardInterrupt):
        return False
    return answer == "y"


def _safe_start(messages, start):
    # Never split an assistant tool request from its responses.
    while start > 1 and messages[start]["role"] == "tool":
        start -= 1
    return start


def _blocked_command_reason(tool_name: str, args: dict) -> str | None:
    """对携带命令文本的敏感工具调用做黑名单预校验（与 mcp_server 同一实现）。

    命中时直接拒绝并返回原因文案；放行返回 None。主机级附加黑名单
    （hosts.json 的 blocked_command_patterns）一并叠加生效。
    """
    if tool_name != "run_ssh_command" or not isinstance(args.get("command"), str):
        return None
    extra: list[str] = []
    try:
        cfg = load_inventory().get_host(args.get("host") or "")
        extra = list(getattr(cfg, "blocked_command_patterns", None) or [])
    except Exception:
        pass
    return validate_command(args["command"], extra)


def _model_messages(messages):
    """Keep the newest tool batch intact. Trim replay only, never the trace."""
    result = messages.copy()
    latest = True
    budget = 4000
    for i in range(len(messages) - 1, 0, -1):
        msg = messages[i]
        if msg["role"] != "tool":
            latest = False
            continue
        content = msg.get("content")
        if latest or not isinstance(content, str):
            continue
        limit = max(MAX_OLD_TOOL_MSG_CHARS, min(1200, budget))
        budget -= min(len(content), limit)
        if len(content) > limit:
            half = limit // 2
            result[i] = dict(msg, content=content[:half] + "\n...[truncated]...\n" + content[-half:])
    return result


class OpsAgent:
    """支持 async with 生命周期管理的多主机运维 MCP Agent。"""

    def __init__(
        self,
        settings: AppSettings | None = None,
        approval_callback: Callable[[str, dict], bool | Awaitable[bool]] | None = None,
        enable_thinking: bool = False,
        verbose: bool = True,
    ) -> None:
        self.settings = settings or load_settings()
        self.store = load_providers_store()
        active_provider = self.store.get_active()
        self.active_provider_id = active_provider.id
        self.client = AsyncOpenAI(
            max_retries=0,
            api_key=active_provider.resolve_api_key() or "unconfigured",
            base_url=active_provider.base_url,
        )
        self.model = active_provider.model or self.settings.openai_model
        self.approval_callback = approval_callback or default_cli_approval
        self.enable_thinking = enable_thinking
        self.verbose = verbose

        self._exit_stack = AsyncExitStack()
        self.session: ClientSession | None = None
        self.openai_tools: list[dict] = []
        self.tool_descriptions: dict[str, str] = {}
        self.prompt_names: list[str] = []
        self.messages: list[dict] = []
        self.session_usage = TokenUsage()

    def reload_provider(self, provider_id: str | None = None) -> ProviderConfig:
        """热切换 AI 供应商/模型（不中断 MCP 连接、不丢失当前对话历史）。"""
        self.store = load_providers_store()
        if provider_id:
            if provider_id not in self.store.providers:
                raise ValueError(f"未知模型配置: {provider_id}")
            self.store.active_provider = provider_id
        active = self.store.get_active()
        self.active_provider_id = active.id
        self.client = AsyncOpenAI(
            max_retries=0,
            api_key=active.resolve_api_key() or "unconfigured",
            base_url=active.base_url,
        )
        self.model = active.model
        return active

    async def compact_context(self, keep_recent: int = 4) -> dict:
        """
        智能上下文压缩：
        用指定的压缩模型把较早的历史对话与工具输出总结为一段高密度摘要，
        保留 system + 摘要 + 最近 keep_recent 条消息，大幅降低后续 Token 消耗且不失忆。
        """
        keep_recent = max(1, keep_recent)
        before_count = len(self.messages)
        if before_count <= keep_recent + 2:
            return {
                "compacted": False,
                "before_messages": before_count,
                "after_messages": before_count,
                "summary": "",
                "message": "当前对话较短，暂无需压缩。",
            }

        system_msg = self.messages[0]
        start = _safe_start(self.messages, before_count - keep_recent)
        if start <= 1:
            return {"compacted": False, "before_messages": before_count,
                    "after_messages": before_count, "summary": "", "message": "No complete history to compact."}
        old_slice = _model_messages(self.messages)[1:start]
        recent_slice = self.messages[start:]

        # 构造待压缩文本（避免把超长原始 JSON 全部塞进去）
        transcript_lines = []
        for m in old_slice:
            role = m.get("role", "unknown")
            content = str(m.get("content") or "")
            if len(content) > 600:
                content = content[:600] + "..."
            if m.get("tool_calls"):
                calls = [tc.get("function", {}).get("name") for tc in m["tool_calls"]]
                transcript_lines.append(f"[{role}] called tools: {calls}")
            elif content:
                transcript_lines.append(f"[{role}] {content}")

        compact_cfg = self.store.get_compact()
        compact_client = AsyncOpenAI(
            max_retries=0,
            api_key=compact_cfg.resolve_api_key() or "unconfigured",
            base_url=compact_cfg.base_url,
        )

        resp = await costs.completion(compact_client, costs.key(compact_cfg),
            model=compact_cfg.model,
            messages=[
                {
                    "role": "system",
                    "content": (
                        "请将以下运维对话历史压缩为一段不超过 250 字的精炼中文/英文要点摘要，"
                        "务必保留：涉及的主机 ID、已查明的关键指标/故障结论、已执行的变更或拒绝的操作。"
                    ),
                },
                {"role": "user", "content": "\n".join(transcript_lines)},
            ],
            temperature=0.1,
            extra_body={"thinking": {"type": "disabled"}},
        )
        costs.record("compact", costs.key(compact_cfg), usage=resp.usage)
        summary = (resp.choices[0].message.content or "").strip()

        summary_msg = {
            "role": "system",
            "content": f"[历史对话压缩摘要]\n{summary}",
        }
        self.messages = [system_msg, summary_msg] + recent_slice
        return {
            "compacted": True,
            "before_messages": before_count,
            "after_messages": len(self.messages),
            "compact_model": compact_cfg.model,
            "summary": summary,
        }

    async def __aenter__(self) -> "OpsAgent":
        self._session_key = secrets.token_hex(32)
        server_params = StdioServerParameters(
            env={
                KEY_ENV: self._session_key,
                **{k: os.environ[k] for k in ("OPSPILOT_KEY_FILE", "OPSPILOT_KNOWN_HOSTS") if k in os.environ},
            },
            command=sys.executable,
            args=["-m", "ops_agent.mcp_server"],
        )
        read_stream, write_stream = await self._exit_stack.enter_async_context(stdio_client(server_params))
        self.session = await self._exit_stack.enter_async_context(ClientSession(read_stream, write_stream))
        await self.session.initialize()

        tools_resp = await self.session.list_tools()
        prompts_resp = await self.session.list_prompts()
        self.prompt_names = [p.name for p in prompts_resp.prompts]

        self.openai_tools = []
        self.tool_descriptions = {}
        for tool in tools_resp.tools:
            desc = tool.description or ""
            self.tool_descriptions[tool.name] = desc
            raw_schema = getattr(tool, "input_schema", None) or getattr(tool, "inputSchema", {})
            self.openai_tools.append(
                {
                    "type": "function",
                    "function": {
                        "name": tool.name,
                        "description": desc,
                        "parameters": _slim_json_schema(raw_schema),
                    },
                }
            )

        # 挂载内置 Coordinator 子代理调度工具
        self.openai_tools.append(SUBAGENT_TOOL_SCHEMA)
        self.tool_descriptions["dispatch_host_subagents"] = SUBAGENT_TOOL_SCHEMA["function"]["description"]

        self.reset_conversation()
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb) -> None:
        await self._exit_stack.aclose()

    def reset_conversation(self) -> None:
        self.messages = [
            {
                "role": "system",
                "content": (
                    "你是 Linux 多主机运维 Agent。原则："
                    "1.先调只读工具查真实数据再回答；"
                    "2.固定工具不够时可用 run_ssh_command（写清 reason，会触发人工审批）；"
                    "3.回答简洁结构化。"
                ),
            }
        ]

    def _select_tools_for_turn(self, user_question: str) -> list[dict]:
        """根据问题意图动态筛选最小工具子集，避免每轮携带全部 工具 Schema 浪费 Token。"""
        q = user_question.lower()
        selected_names: set[str] = set()

        for keywords, tool_names in TOOL_ROUTE_RULES:
            if any(kw in q for kw in keywords):
                selected_names.update(tool_names)

        # 未命中任何特定意图时，回退到全量工具，保证零漏召回
        if not selected_names:
            return self.openai_tools

        # Carry over tools from just the preceding turn.
        for msg in reversed(self.messages[:-1]):
            if msg["role"] == "user":
                break
            for tc in msg.get("tool_calls") or []:
                name = tc.get("function", {}).get("name")
                if name:
                    selected_names.add(name)

        return [t for t in self.openai_tools if t["function"]["name"] in selected_names]

    def is_sensitive_tool(self, tool_name: str) -> bool:
        return tool_name in SENSITIVE_TOOLS or "[敏感操作]" in self.tool_descriptions.get(tool_name, "")

    def _compact_history(self) -> None:
        """上下文防膨胀：压缩较早轮次中冗长的工具原始输出，并限制历史消息总数。"""
        if len(self.messages) <= 8:
            return
        # 保留 system + 最近 6 条原样，更早的 tool 消息截断为简短摘要
        for msg in self.messages[1:-6]:
            if msg.get("role") == "tool" and isinstance(msg.get("content"), str):
                if len(msg["content"]) > MAX_OLD_TOOL_MSG_CHARS:
                    msg["content"] = msg["content"][:MAX_OLD_TOOL_MSG_CHARS // 2] + "\n...(历史工具输出已压缩)" + msg["content"][-(MAX_OLD_TOOL_MSG_CHARS // 2):]
        if len(self.messages) > MAX_HISTORY_MESSAGES:
            start = _safe_start(self.messages, len(self.messages) - MAX_HISTORY_MESSAGES + 1)
            self.messages = [self.messages[0]] + self.messages[start:]

    @staticmethod
    def _extract_tool_text(call_result) -> str:
        parts = []
        for block in call_result.content:
            text = getattr(block, "text", None)
            parts.append(text if text is not None else str(block))
        return "\n".join(parts) if parts else "(工具未返回内容)"

    async def get_inspection_prompt(self, host: str = "") -> str:
        return f"/inspect {host}".strip()

    @costs.budget_task
    async def ask(
        self,
        user_question: str,
        max_steps: int = 8,
        on_token: Callable[[str], Awaitable[Any]] | None = None,
        on_tool_start: Callable[[str, dict], Awaitable[Any]] | None = None,
        on_tool_end: Callable[[ToolCallTrace], Awaitable[Any]] | None = None,
        on_route: Callable[[list[str], int], Awaitable[Any]] | None = None,
        *, read_only_host: str | None = None,
    ) -> AgentTurnResult:
        assert self.session is not None
        turn_start = time.perf_counter()
        if user_question.split()[:1] == ["/inspect"] or user_question.strip() in {"日常巡检", "巡检"}:
            parts = user_question.split(maxsplit=1)
            cfg = load_inventory().get_host(parts[1] if len(parts) > 1 else "")
            report = await inspect_local(cfg)
            answer = "本地巡检 · 0 Token\n\n" + format_notification_markdown([report])[1]
            self._compact_history()
            self.messages.extend([{"role": "user", "content": user_question},
                                  {"role": "assistant", "content": answer}])
            if on_token:
                await on_token(answer)
            if self.verbose:
                print(answer)
            return AgentTurnResult(answer=answer, total_duration_ms=int((time.perf_counter()-turn_start)*1000))

        main_key = f"{self.active_provider_id}/{self.model}"
        cheap = None if self.enable_thinking else costs.route(self.store, user_question)
        args = (user_question, max_steps, on_token, on_tool_start, on_tool_end, on_route,
                turn_start, main_key, cheap, read_only_host)
        if cheap:
            async with AsyncOpenAI(max_retries=0, api_key=cheap.resolve_api_key(), base_url=cheap.base_url) as client:
                return await self._ask_model(*args, client, cheap.model)
        return await self._ask_model(*args, self.client, self.model)

    async def _ask_model(self, user_question, max_steps, on_token, on_tool_start, on_tool_end,
                         on_route, turn_start, main_key, cheap, read_only_host, client, model):
        # 如果开启了自动上下文压缩且历史消息超过阈值，先自动做一次摘要压缩
        if not cheap and self.store.auto_compact_enabled and len(self.messages) >= self.store.auto_compact_threshold:
            try:
                await self.compact_context(keep_recent=4)
            except Exception:
                self._compact_history()
        else:
            self._compact_history()
        self.messages.append({"role": "user", "content": user_question})
        traces: list[ToolCallTrace] = []
        turn_usage = TokenUsage()
        final_answer = ""
        active_tools = self._select_tools_for_turn(user_question)
        turn_start_idx = len(self.messages) - 1
        if cheap:
            allowed = {"list_hosts", "check_system_health", "check_docker_status",
                       "check_docker_stats", "list_processes", "check_listening_ports"}
            active_tools = [t for t in active_tools if t["function"]["name"] in allowed]
        if read_only_host is not None:
            allowed = SUBAGENT_ALLOWED_TOOLS | {"check_service_status", "read_remote_log", "search_runbooks"}
            active_tools = [t for t in self.openai_tools if t["function"]["name"] in allowed]
        active_names = [t["function"]["name"] for t in active_tools]
        if on_route is not None:
            await on_route(active_names, len(self.openai_tools))
        if self.verbose and len(active_tools) < len(self.openai_tools):
            print(f"[省Token路由] 本轮仅挂载 {len(active_tools)}/{len(self.openai_tools)} 个相关工具: {active_names}")

        for step in range(1, min(8, max_steps) + 1):
            if self.verbose:
                print(f"\n--- [第 {step} 轮思考] ---")

            sent = [self.messages[0], *self.messages[turn_start_idx:]] if cheap else self.messages
            reported = None
            stream = await costs.completion(client, costs.key(cheap) if cheap else main_key,
                model=model,
                messages=_model_messages(sent),
                tools=active_tools,
                temperature=0.2,
                stream=True,
                stream_options={"include_usage": True},
                extra_body={"thinking": {"type": "enabled" if self.enable_thinking else "disabled"}},
            )

            content_parts: list[str] = []
            tool_calls_map: dict[int, dict] = {}
            printed_thinking = False
            printed_header = False

            async for chunk in stream:
                usage_obj = getattr(chunk, "usage", None)
                if usage_obj is not None:
                    reported = usage_obj
                    p_tok = getattr(usage_obj, "prompt_tokens", 0) or 0
                    c_tok = getattr(usage_obj, "completion_tokens", 0) or 0
                    details = getattr(usage_obj, "prompt_tokens_details", None)
                    cached = getattr(details, "cached_tokens", 0) or 0 if details else 0
                    turn_usage.add(p_tok, c_tok, cached)
                    self.session_usage.add(p_tok, c_tok, cached)

                if not chunk.choices:
                    continue
                delta = chunk.choices[0].delta

                reasoning = getattr(delta, "reasoning_content", None)
                if reasoning and self.verbose:
                    if not printed_thinking:
                        print("[深度思考] ", end="", flush=True)
                        printed_thinking = True
                    print(reasoning, end="", flush=True)

                if delta.content:
                    if on_token is not None:
                        await on_token(delta.content)
                    if self.verbose:
                        if printed_thinking and not printed_header:
                            print()
                        if not printed_header:
                            print("助手：", end="", flush=True)
                            printed_header = True
                        print(delta.content, end="", flush=True)
                    content_parts.append(delta.content)

                if delta.tool_calls:
                    for tc in delta.tool_calls:
                        idx = tc.index
                        if idx not in tool_calls_map:
                            tool_calls_map[idx] = {
                                "id": "",
                                "type": "function",
                                "function": {"name": "", "arguments": ""},
                            }
                        if tc.id:
                            tool_calls_map[idx]["id"] += tc.id
                        if tc.function and tc.function.name:
                            tool_calls_map[idx]["function"]["name"] += tc.function.name
                        if tc.function and tc.function.arguments:
                            tool_calls_map[idx]["function"]["arguments"] += tc.function.arguments

            costs.record("economy" if cheap else "main", costs.key(cheap) if cheap else main_key,
                         main_key, reported)
            if self.verbose and printed_header:
                print()

            full_content = "".join(content_parts)
            tool_calls = [tool_calls_map[i] for i in sorted(tool_calls_map.keys())]

            if not tool_calls:
                final_answer = full_content
                self.messages.append({"role": "assistant", "content": full_content})
                break

            self.messages.append(
                {
                    "role": "assistant",
                    "content": full_content or None,
                    "tool_calls": tool_calls,
                }
            )

            for tc in tool_calls:
                tool_name = tc["function"]["name"]
                if (cheap or read_only_host is not None) and tool_name not in active_names:
                    self.messages.append({"role": "tool", "tool_call_id": tc["id"], "content": "Read-only route: unavailable"})
                    continue
                raw_args = tc["function"]["arguments"] or "{}"
                args = json.loads(raw_args)
                if read_only_host is not None and tool_name != "search_runbooks":
                    args["host"] = read_only_host
                sensitive = self.is_sensitive_tool(tool_name)

                approved_args = None
                if sensitive:
                    # 先做危险命令硬校验（与 mcp_server 同一黑名单实现）：
                    # 被拦截的命令不进入人工审批，也不消耗一次性审批凭据；
                    # 审批通过后 MCP 侧还会再校验一次（纵深防御）。
                    blocked_reason = _blocked_command_reason(tool_name, args)
                    if blocked_reason:
                        tool_output = blocked_reason
                        if self.verbose:
                            print(f"[安全拦截] {tool_output}")
                        write_audit_log(self.model, tool_name, args, True, False, 0, tool_output,
                                        event="command_blocked")
                        trace = ToolCallTrace(tool_name, args, True, False, 0, tool_output)
                        traces.append(trace)
                        if on_tool_end is not None:
                            await on_tool_end(trace)
                        self.messages.append({"role": "tool", "tool_call_id": tc["id"], "content": tool_output})
                        continue
                    approved_args = args.copy()
                    res_approval = self.approval_callback(tool_name, args)
                    approved = await res_approval if inspect.isawaitable(res_approval) else res_approval
                    if approved is not True:
                        tool_output = f"操作已取消：运维人员拒绝执行敏感工具 {tool_name}({args})。"
                        if self.verbose:
                            print(f"[已拒绝] {tool_output}")
                        write_audit_log(self.model, tool_name, args, True, False, 0, tool_output, event='approval_denied')
                        trace = ToolCallTrace(tool_name, args, True, False, 0, tool_output)
                        traces.append(trace)
                        if on_tool_end is not None:
                            await on_tool_end(trace)
                        self.messages.append({"role": "tool", "tool_call_id": tc["id"], "content": tool_output})
                        continue

                if on_tool_start is not None:
                    await on_tool_start(tool_name, args)
                if self.verbose:
                    print(f"[MCP call_tool] {tool_name}({json.dumps(args, ensure_ascii=False)})")

                t0 = time.perf_counter()
                event = 'tool_returned'
                if tool_name == "dispatch_host_subagents":
                    tool_output = await run_parallel_host_subagents(
                        usage_key=main_key,
                        client=client,
                        model=model,
                        session=self.session,
                        all_openai_tools=self.openai_tools,
                        host_ids=args.get("host_ids"),
                        goal=args.get("goal") or "检查负载、内存、磁盘与 Docker 容器状态",
                    )
                else:
                    if tool_name in SENSITIVE_TOOLS:
                        if approved_args is None or approved_args != args:
                            raise PermissionError('审批参数已更改，请重新发起审批。')
                        meta = grant(self._session_key, tool_name, approved_args)
                        result = await self.session.call_tool(tool_name, args, meta=meta)
                    else:
                        result = await self.session.call_tool(tool_name, args)
                    if getattr(result, 'isError', False):
                        event = 'mcp_error'
                    tool_output = self._extract_text(result) if hasattr(self, "_extract_text") else self._extract_tool_text(result)
                duration_ms = int((time.perf_counter() - t0) * 1000)

                preview = tool_output.replace("\n", " | ")
                if len(preview) > 140:
                    preview = preview[:140] + "..."
                if self.verbose:
                    print(f"[MCP 返回] ({duration_ms}ms) {preview}")

                write_audit_log(self.model, tool_name, args, sensitive, True, duration_ms, preview, event=event)
                trace = ToolCallTrace(tool_name, args, sensitive, True, duration_ms, tool_output)
                traces.append(trace)
                if on_tool_end is not None:
                    await on_tool_end(trace)
                self.messages.append({"role": "tool", "tool_call_id": tc["id"], "content": tool_output})

        total_ms = int((time.perf_counter() - turn_start) * 1000)
        if self.verbose and turn_usage.total_tokens > 0:
            cache_note = f", 缓存命中 {turn_usage.cached_tokens}" if turn_usage.cached_tokens else ""
            print(
                f"\n[Token] 本轮: 输入 {turn_usage.prompt_tokens} / 输出 {turn_usage.completion_tokens}"
                f"{cache_note} | 本次会话累计: {self.session_usage.total_tokens}"
            )
        return AgentTurnResult(
            answer=final_answer,
            tool_traces=traces,
            total_duration_ms=total_ms,
            usage=turn_usage,
        )
