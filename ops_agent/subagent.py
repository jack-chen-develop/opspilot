"""
多主机并行 Subagent（子代理）模块 —— 极简教学级实现

核心原理（其实一点都不神秘）：
1. 单 Agent 是一个独立的 `while/for` 循环 + 一份 `messages` 列表。
2. Subagent 就是主 Agent 用 `asyncio.gather()` **同时启动 N 个独立的轻量循环**：
   - 每个 Subagent 拥有**完全隔离的临时 `local_messages`**，只负责巡检 1 台主机；
   - 查完后只交回一份 ~150 字的精炼摘要；
   - 几千行原始日志随着 Subagent 函数结束直接销毁，**绝不污染主 Agent 的上下文**！
"""

import asyncio
import json
import time

from mcp import ClientSession
from openai import AsyncOpenAI

from ops_agent.config import load_inventory

# Subagent 严格只允许使用只读巡检工具（绝不执行写操作）
SUBAGENT_ALLOWED_TOOLS = {
    "check_system_health",
    "diagnose_hardware",
    "check_docker_status",
    "check_docker_stats",
    "read_docker_logs",
    "list_processes",
    "check_listening_ports",
    "diagnose_mysql",
    "diagnose_redis",
}


def _extract_text(call_result) -> str:
    parts = []
    for block in call_result.content:
        text = getattr(block, "text", None)
        parts.append(text if text is not None else str(block))
    return "\n".join(parts) if parts else "(无输出)"


async def run_host_subagent(
    client: AsyncOpenAI,
    model: str,
    session: ClientSession,
    readonly_tools: list[dict],
    host_id: str,
    goal: str,
    max_steps: int = 4,
    usage_key: str = "",
) -> dict:
    """针对单台主机运行一个上下文隔离的只读 Subagent。"""
    t0 = time.perf_counter()
    tools_used: list[str] = []
    total_tokens = 0

    # 关键点：每个 Subagent 拥有独立的临时 messages，用完即焚，不撑爆主对话！
    local_messages: list[dict] = [
        {
            "role": "system",
            "content": (
                f"你是专注巡检单台主机 `{host_id}` 的只读子 Agent。"
                f"调用工具时务必传 host='{host_id}'。"
                "拿到数据后用不超过 120 字简洁总结：状态(正常/关注/告警)、关键数值、发现的风险。"
            ),
        },
        {"role": "user", "content": f"请对主机 `{host_id}` 执行以下只读排查：{goal}"},
    ]

    final_summary = ""
    for _ in range(max_steps):
        from ops_agent import costs
        resp = await costs.completion(client, usage_key or model,
            model=model,
            messages=local_messages,
            tools=readonly_tools,
            temperature=0.1,
            extra_body={"thinking": {"type": "disabled"}},
        )
        costs.record("subagent", usage_key or model, usage=resp.usage)
        if resp.usage:
            total_tokens += (resp.usage.prompt_tokens or 0) + (resp.usage.completion_tokens or 0)

        msg = resp.choices[0].message
        tool_calls = msg.tool_calls or []

        # 没有工具调用 -> 子 Agent 完成任务，break 返回精炼摘要
        if not tool_calls:
            final_summary = (msg.content or "").strip()
            break

        local_messages.append(
            {
                "role": "assistant",
                "content": msg.content or None,
                "tool_calls": [
                    {
                        "id": tc.id,
                        "type": "function",
                        "function": {"name": tc.function.name, "arguments": tc.function.arguments},
                    }
                    for tc in tool_calls
                ],
            }
        )

        # 并行执行该子 Agent 本轮请求的多个只读 MCP 工具
        async def _exec_one(tc):
            name = tc.function.name
            args = json.loads(tc.function.arguments or "{}")
            if name not in SUBAGENT_ALLOWED_TOOLS:
                return tc.id, "Tool unavailable in read-only mode"
            args["host"] = host_id
            tools_used.append(name)
            res = await session.call_tool(name, args)
            return tc.id, _extract_text(res)

        results = await asyncio.gather(*(_exec_one(tc) for tc in tool_calls))
        for tc_id, output in results:
            local_messages.append({"role": "tool", "tool_call_id": tc_id, "content": output})

    duration_ms = int((time.perf_counter() - t0) * 1000)
    return {
        "host_id": host_id,
        "duration_ms": duration_ms,
        "tools_used": tools_used,
        "subagent_tokens": total_tokens,
        "summary": final_summary or "(子 Agent 未返回摘要)",
    }


async def run_parallel_host_subagents(
    client: AsyncOpenAI,
    model: str,
    session: ClientSession,
    all_openai_tools: list[dict],
    host_ids: list[str] | None = None,
    goal: str = "检查系统负载、内存、磁盘与 Docker 容器健康状态",
    usage_key: str = "",
) -> str:
    """
    Coordinator 并发调度入口：
    同时为多台主机派发独立的 Subagent，合并精炼结果后返回给主 Agent。
    """
    inv = load_inventory()
    if host_ids:
        targets = [hid for hid in host_ids if hid in inv.hosts and inv.hosts[hid].enabled]
    else:
        targets = [h.host_id for h in inv.enabled_hosts()]

    targets = list(dict.fromkeys(targets))
    if not targets:
        return "没有可用的已启用主机。"

    readonly_tools = [
        t for t in all_openai_tools if t["function"]["name"] in SUBAGENT_ALLOWED_TOOLS
    ]

    t0 = time.perf_counter()
    # 核心：asyncio.gather 并发执行所有主机的 Subagent！
    reports = await asyncio.gather(
        *(
            run_host_subagent(client, model, session, readonly_tools, hid, goal, usage_key=usage_key)
            for hid in targets
        ),
        return_exceptions=True,
    )
    wall_ms = int((time.perf_counter() - t0) * 1000)

    formatted = []
    for hid, rep in zip(targets, reports):
        if isinstance(rep, Exception):
            formatted.append({"host_id": hid, "error": str(rep)})
        else:
            formatted.append(rep)

    return json.dumps(
        {
            "parallel_hosts": len(targets),
            "wall_clock_ms": wall_ms,
            "subagent_reports": formatted,
        },
        ensure_ascii=False,
        indent=2,
    )
