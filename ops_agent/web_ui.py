"""
Chainlit 开源高颜值 Web 控制台：
- 完整复用 OpsAgent（动态省 Token 工具路由、多主机 SSH 长连接池、经验库、审计日志）
- 每个 MCP 工具调用渲染为可折叠的精致 Step 卡片（含入参、耗时、输出）
- 敏感变更工具弹出可视化「批准执行 / 拒绝」审批按钮（Human-in-the-loop）
- 实时流式打字机输出 + 底部 Token 消耗统计
"""

import json

import chainlit as cl

from ops_agent.agent import OpsAgent, ToolCallTrace
from ops_agent.audit import read_recent_audit_logs
from ops_agent.config import load_inventory
from ops_agent.memory import load_runbooks


async def web_approval_callback(tool_name: str, args: dict) -> bool:
    """在 Chainlit 界面弹出交互式人工审批按钮。"""
    args_pretty = json.dumps(args, ensure_ascii=False, indent=2)
    res = await cl.AskActionMessage(
        content=(
            f"### ⚠️ 敏感操作人工审批\n"
            f"模型申请在远程主机执行敏感操作，请确认是否放行：\n"
            f"- **工具名称**：`{tool_name}`\n"
            f"- **传入参数**：\n```json\n{args_pretty}\n```"
        ),
        actions=[
            cl.Action(name="approve", payload={"value": "approve"}, label="✅ 批准执行"),
            cl.Action(name="reject", payload={"value": "reject"}, label="❌ 拒绝操作"),
        ],
        timeout=120,
    ).send()

    if not res:
        return False
    return res.get("payload", {}).get("value") == "approve"


@cl.set_starters
async def set_starters():
    inv = load_inventory()
    default_host = inv.default_host or "test-01"
    return [
        cl.Starter(
            label=f"巡检默认主机 ({default_host})",
            message=f"/inspect {default_host}",
        ),
        cl.Starter(
            label="查看所有主机清单",
            message="/hosts",
        ),
        cl.Starter(
            label="查看 Docker 容器资源占用",
            message="看看现在哪些 Docker 容器占用内存和 CPU 最多？",
        ),
        cl.Starter(
            label="查看运维经验库",
            message="/memory",
        ),
    ]


@cl.on_chat_start
async def on_chat_start():
    agent = OpsAgent(
        approval_callback=web_approval_callback,
        enable_thinking=False,
        verbose=False,
    )
    await agent.__aenter__()
    cl.user_session.set("agent", agent)


@cl.on_chat_end
async def on_chat_end():
    agent: OpsAgent | None = cl.user_session.get("agent")
    if agent is not None:
        await agent.__aexit__(None, None, None)
        cl.user_session.set("agent", None)


@cl.on_message
async def on_message(message: cl.Message):
    agent: OpsAgent = cl.user_session.get("agent")
    text = message.content.strip()
    if not text:
        return

    # 快捷斜杠指令处理（零 Token 消耗）
    if text == "/hosts":
        inv = load_inventory()
        rows = ["| 主机 ID | 地址 | 状态 | 说明 |", "|---|---|---|---|"]
        for cfg in inv.hosts.values():
            badge = "🟢 启用" if cfg.enabled else "⚪ 禁用"
            default_tag = " *(默认)*" if cfg.host_id == inv.default_host else ""
            rows.append(f"| `{cfg.host_id}`{default_tag} | `{cfg.hostname}:{cfg.port}` | {badge} | {cfg.description} |")
        await cl.Message(content="\n".join(rows)).send()
        return

    if text == "/memory":
        entries = load_runbooks()
        if not entries:
            await cl.Message(content="运维经验库暂无记录。排障后可以让助手调用 `save_runbook` 沉淀经验。").send()
            return
        lines = [f"### 📚 运维经验库（共 {len(entries)} 条）"]
        for e in entries:
            lines.append(f"- **`{e.id}` ({e.host}) {e.title}**\n  - 现象：{e.symptoms}\n  - 根因：{e.root_cause}\n  - 方案：{e.solution}")
        await cl.Message(content="\n".join(lines)).send()
        return

    if text == "/audit":
        records = read_recent_audit_logs(10)
        if not records:
            await cl.Message(content="暂无审计日志记录。").send()
            return
        rows = ["| 时间 | 主机 | 工具 | 类型/审批 | 耗时 |", "|---|---|---|---|---|"]
        for r in records:
            tag = ("⚠️ 敏感" if r["sensitive"] else "只读") + "/" + ("✅ 放行" if r["approved"] else "❌ 拒绝")
            rows.append(f"| `{r['timestamp']}` | `{r['host']}` | `{r['tool']}` | {tag} | {r['duration_ms']}ms |")
        await cl.Message(content="\n".join(rows)).send()
        return

    if text == "/think":
        agent.enable_thinking = not agent.enable_thinking
        state = "🟢 开启（适合复杂排障）" if agent.enable_thinking else "⚪ 关闭（响应更快、更省 Token）"
        await cl.Message(content=f"深度思考已切换为：{state}").send()
        return

    if text == "/reset":
        agent.reset_conversation()
        await cl.Message(content="对话上下文已清空，后续提问将重新计算上下文以节省 Token。").send()
        return

    if text.startswith("/inspect"):
        parts = text.split()
        host = parts[1] if len(parts) > 1 else ""
        text = await agent.get_inspection_prompt(host=host)

    # 正常 Agent 对话：流式输出 + 折叠 Tool Step 卡片
    reply_msg = cl.Message(content="")
    active_steps: dict[str, cl.Step] = {}
    routed_info = {"text": ""}

    async def on_route(active_names: list[str], total_count: int):
        if len(active_names) < total_count:
            routed_info["text"] = f"省 Token 路由 {len(active_names)}/{total_count} 工具"

    async def on_token(chunk: str):
        await reply_msg.stream_token(chunk)

    async def on_tool_start(tool_name: str, args: dict):
        step = cl.Step(name=f"MCP: {tool_name}", type="tool")
        step.input = json.dumps(args, ensure_ascii=False, indent=2)
        await step.__aenter__()
        active_steps[tool_name] = step

    async def on_tool_end(trace: ToolCallTrace):
        step = active_steps.pop(trace.tool_name, None)
        if step is not None:
            status = "✅" if trace.approved else "❌ 已拒绝"
            step.name = f"MCP: {trace.tool_name} ({trace.duration_ms}ms {status})"
            step.output = trace.output
            await step.__aexit__(None, None, None)

    result = await agent.ask(
        text,
        on_token=on_token,
        on_tool_start=on_tool_start,
        on_tool_end=on_tool_end,
        on_route=on_route,
    )

    # 在回答末尾附带清爽的 Token 与路由元信息
    u = result.usage
    meta_parts = []
    if routed_info["text"]:
        meta_parts.append(routed_info["text"])
    if u.total_tokens > 0:
        meta_parts.append(f"本轮 Token: 输入 {u.prompt_tokens} / 输出 {u.completion_tokens}（累计 {agent.session_usage.total_tokens}）")
    if meta_parts:
        await reply_msg.stream_token("\n\n---\n<sub>⚡ " + " · ".join(meta_parts) + "</sub>")

    await reply_msg.send()
