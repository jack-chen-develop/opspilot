"""
统一工程化 CLI 入口：
  python main.py chat                       # 交互式多主机运维对话
  python main.py inspect [--host test-01]   # 单次全主机/指定主机结构化巡检 + 异常推送
  python main.py schedule --daily 09:00     # 定时巡检守护（或 --interval 60）
  python main.py eval                       # 运行自动化评测集并输出评分报告
  python main.py server [--http]            # 独立启动标准 MCP Server
"""

import argparse
import asyncio
import json
import subprocess
import sys
from pathlib import Path

from ops_agent.agent import OpsAgent
from ops_agent.costs import BudgetError
from ops_agent.audit import print_recent_audit_logs
from ops_agent.config import load_inventory
from ops_agent.mcp_server import run_server
from ops_agent.memory import load_runbooks
from ops_agent.scheduler import run_inspection_once, run_scheduler


async def run_chat(single_question: str = "") -> None:
    inv = load_inventory()
    print("正在启动多主机运维 MCP Agent ...")
    async with OpsAgent(enable_thinking=False, verbose=True) as agent:
        print("=" * 60)
        print("多主机运维 MCP Agent 已就绪！")
        print(f"  模型      : {agent.model}")
        print(f"  默认主机  : {inv.default_host}")
        print(f"  已启用主机: {[h.host_id for h in inv.enabled_hosts()]}")
        print(f"  已加载工具: {[t['function']['name'] for t in agent.openai_tools]}")
        print(f"  需人工审批: {[t['function']['name'] for t in agent.openai_tools if agent.is_sensitive_tool(t['function']['name'])]}")
        print("=" * 60)

        if single_question:
            if single_question.startswith("/inspect"):
                parts = single_question.split()
                host = parts[1] if len(parts) > 1 else ""
                single_question = await agent.get_inspection_prompt(host=host)
            try:
                await agent.ask(single_question)
            except BudgetError as exc:
                print(exc)
            return

        print("\n快捷指令：")
        print("  /hosts              查看当前所有配置主机")
        print("  /inspect [host_id]  执行日常巡检（可指定主机 ID）")
        print("  /memory             查看已沉淀的运维经验库（Runbooks）")
        print("  /tokens             查看当前会话 Token 消耗统计")
        print("  /think              切换深度思考开关（默认关闭，更快且省 Token）")
        print("  /audit              查看最近 10 条操作审计日志")
        print("  /compact            智能压缩历史上下文（保留要点并大幅省 Token）")
        print("  /reset              清空当前对话上下文（长对话后可显著省 Token）")
        print("  exit                退出")

        while True:
            try:
                user_input = input("\n你：").strip()
            except (EOFError, KeyboardInterrupt):
                print("\n再见！")
                break
            if not user_input:
                continue
            if user_input.lower() in {"exit", "quit", "q"}:
                print("再见！")
                break
            if user_input == "/hosts":
                inv = load_inventory()
                print(
                    json.dumps(
                        {
                            "default_host": inv.default_host,
                            "hosts": {k: {"hostname": v.hostname, "enabled": v.enabled, "desc": v.description} for k, v in inv.hosts.items()},
                        },
                        ensure_ascii=False,
                        indent=2,
                    )
                )
                continue
            if user_input == "/think":
                agent.enable_thinking = not agent.enable_thinking
                state = "开启" if agent.enable_thinking else "关闭"
                print(f"[设置] 深度思考已{state}")
                continue
            if user_input == "/audit":
                print_recent_audit_logs()
                continue
            if user_input == "/memory":
                entries = load_runbooks()
                if not entries:
                    print("[经验库] 暂无记录。排障后可以让助手调用 save_runbook 沉淀经验。")
                else:
                    print(f"\n=== 运维经验库（共 {len(entries)} 条）===")
                    for e in entries:
                        print(f"- [{e.id}] ({e.host}) {e.title} | 根因: {e.root_cause} | 方案: {e.solution}")
                continue
            if user_input == "/tokens":
                u = agent.session_usage
                print(
                    f"[Token 统计] 输入: {u.prompt_tokens} | 输出: {u.completion_tokens} | "
                    f"缓存命中: {u.cached_tokens} | 合计: {u.total_tokens}"
                )
                continue
            if user_input == "/compact":
                res = await agent.compact_context()
                if res.get("compacted"):
                    print(
                        f"[压缩完成] 消息数 {res['before_messages']} -> {res['after_messages']} "
                        f"(模型: {res['compact_model']})\n摘要: {res['summary']}"
                    )
                else:
                    print(f"[压缩跳过] {res.get('message')}")
                continue
            if user_input == "/reset":
                agent.reset_conversation()
                print("[设置] 对话历史已清空。")
                continue
            if user_input.startswith("/inspect"):
                parts = user_input.split()
                host = parts[1] if len(parts) > 1 else ""
                user_input = await agent.get_inspection_prompt(host=host)
                print(f"[已加载巡检模板]\n{user_input}")

            try:
                await agent.ask(user_input)
            except BudgetError as exc:
                print(exc)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="AI Ops Agent & MCP 工程化运维助手（不传参数默认启动 chat 交互模式）")
    sub = parser.add_subparsers(dest="command")

    p_chat = sub.add_parser("chat", help="启动交互式多主机运维对话")
    p_chat.add_argument("question", nargs="*", help="可选：直接传入单次提问")

    p_inspect = sub.add_parser("inspect", help="执行一次结构化巡检并按需推送告警")
    p_inspect.add_argument("--host", default="", help="指定主机 ID（留空则巡检全部启用主机）")
    p_inspect.add_argument("--no-notify", action="store_true", help="仅终端输出，不发 Webhook 推送")

    p_sched = sub.add_parser("schedule", help="启动定时巡检守护进程")
    p_sched.add_argument("--interval", type=int, default=None, help="每隔 N 分钟巡检一次")
    p_sched.add_argument("--daily", type=str, default=None, help="每天固定时间巡检（如 09:00）")
    p_sched.add_argument("--host", default="", help="指定主机 ID（留空则巡检全部启用主机）")

    p_eval = sub.add_parser("eval", help="运行自动化评测集并输出得分报告")
    p_eval.add_argument("--limit", type=int, default=0, help="仅运行前 N 道用例（0 表示全部）")

    p_server = sub.add_parser("server", help="独立启动标准 MCP Server")
    p_server.add_argument("--http", action="store_true", help="以 Streamable HTTP 模式启动")

    p_web = sub.add_parser("web", help="启动 OpsPilot 现代 Web 运维仪表盘（FastAPI + React）")
    p_web.add_argument("--port", type=int, default=8000, help="Web 服务监听端口，默认 8000")
    p_web.add_argument("--chainlit", action="store_true", help="使用旧版 Chainlit 界面")

    return parser


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()

    # 在 IDE（如 PyCharm）直接点运行不带参数时，默认进入交互式 chat 模式
    if args.command is None or args.command == "chat":
        question = " ".join(getattr(args, "question", []))
        asyncio.run(run_chat(question))
    elif args.command == "inspect":
        asyncio.run(run_inspection_once(host_id=args.host, notify=not args.no_notify, verbose=True))
    elif args.command == "schedule":
        try:
            asyncio.run(run_scheduler(interval_minutes=args.interval, daily_time=args.daily, host_id=args.host))
        except KeyboardInterrupt:
            print("\n定时巡检已停止。")
    elif args.command == "eval":
        from evals.run_eval import run_eval_suite

        asyncio.run(run_eval_suite(limit=args.limit))
    elif args.command == "server":
        run_server(http_mode=args.http)
    elif args.command == "web":
        if args.chainlit:
            web_ui_path = Path(__file__).resolve().parent / "ops_agent" / "web_ui.py"
            cmd = [sys.executable, "-m", "chainlit", "run", str(web_ui_path), "--port", str(args.port)]
            print(f"正在启动 Chainlit Web 控制台：http://localhost:{args.port} （Ctrl+C 停止）")
            subprocess.run(cmd, check=False)
        else:
            import uvicorn

            print(f"正在启动 OpsPilot 现代 Web 运维控制台：http://localhost:{args.port} （Ctrl+C 停止）")
            uvicorn.run("ops_agent.api_server:app", host="127.0.0.1", port=args.port, log_level="info")


if __name__ == "__main__":
    main()
