"""
操作审计日志模块：记录每次 MCP 工具调用的时间、主机、参数、审批状态、耗时和结果摘要。
"""

import json
from datetime import datetime
from collections import deque

from ops_agent.redactor import redact_secrets

from ops_agent.config import AUDIT_LOG_PATH


def write_audit_log(
    model: str,
    tool_name: str,
    args: dict,
    sensitive: bool,
    approved: bool,
    duration_ms: int,
    result_preview: str,
    event: str = "tool_returned",
) -> None:
    record = {
        "timestamp": datetime.now().astimezone().isoformat(timespec="seconds"),
        "host": args.get("host") or "default",
        "model": model,
        "event": event,
        "tool": tool_name,
        "args": {k: v if k in {"host", "lines", "limit", "days"} and type(v) in (str, int)
                 else "[REDACTED]" for k, v in args.items()},
        "sensitive": sensitive,
        "approved": approved,
        "duration_ms": duration_ms,
        "result_preview": "[REDACTED]" if sensitive or tool_name == "save_runbook"
                          else redact_secrets(result_preview)[:200],
    }
    with AUDIT_LOG_PATH.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


def read_recent_audit_logs(count: int = 10) -> list[dict]:
    if not AUDIT_LOG_PATH.exists():
        return []
    if count <= 0:
        return []
    with AUDIT_LOG_PATH.open(encoding="utf-8") as stream:
        lines = deque(stream, maxlen=count)
    return [json.loads(line) for line in lines if line.strip()]


def print_recent_audit_logs(count: int = 10) -> None:
    records = read_recent_audit_logs(count)
    if not records:
        print("[审计日志] 暂无记录。")
        return
    print(f"\n=== 最近 {len(records)} 条操作审计日志 ({AUDIT_LOG_PATH.name}) ===")
    for rec in records:
        flag = "敏感" if rec["sensitive"] else "只读"
        status = "放行" if rec["approved"] else "拒绝"
        print(
            f"[{rec['timestamp']}] [{rec['host']}] ({flag}/{status}) "
            f"{rec['tool']}({json.dumps(rec['args'], ensure_ascii=False)}) - {rec['duration_ms']}ms"
        )
