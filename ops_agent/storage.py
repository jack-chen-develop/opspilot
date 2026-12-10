"""
SQLite 巡检历史持久化模块（零外部依赖，数据存放在 data/opspilot.db）：
- 每次主机探活或巡检时自动记录负载、内存%、磁盘%、容器数快照
- 支持按主机与天数查询历史趋势，供 MCP 工具与前端趋势图使用
"""

import json
import sqlite3
import uuid
from datetime import datetime, timedelta

from ops_agent.config import PROJECT_ROOT

DB_PATH = PROJECT_ROOT / "data" / "opspilot.db"


def _get_conn() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS metric_snapshots (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp TEXT NOT NULL,
            host_id TEXT NOT NULL,
            load_1m REAL DEFAULT 0,
            mem_percent REAL DEFAULT 0,
            disk_percent REAL DEFAULT 0,
            containers TEXT DEFAULT '',
            status TEXT DEFAULT 'ONLINE',
            summary TEXT DEFAULT ''
        )
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_snapshots_host_ts ON metric_snapshots (host_id, timestamp)"
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS chat_sessions (
            id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            llm_messages TEXT NOT NULL,
            ui_messages TEXT NOT NULL,
            usage_json TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """
    )
    conn.commit()
    return conn


def record_metric_snapshot(
    host_id: str,
    load_1m: float = 0.0,
    mem_percent: float = 0.0,
    disk_percent: float = 0.0,
    containers: str = "",
    status: str = "ONLINE",
    summary: str = "",
) -> None:
    ts = datetime.now().astimezone().isoformat(timespec="seconds")
    with _get_conn() as conn:
        conn.execute(
            """
            INSERT INTO metric_snapshots (timestamp, host_id, load_1m, mem_percent, disk_percent, containers, status, summary)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (ts, host_id, load_1m, mem_percent, disk_percent, containers, status, summary[:300]),
        )
        conn.commit()


def query_metric_snapshots(host_id: str = "", days: int = 7, limit: int = 50) -> list[dict]:
    since = (datetime.now().astimezone() - timedelta(days=max(1, min(days, 90)))).isoformat(timespec="seconds")
    limit = max(1, min(limit, 200))
    with _get_conn() as conn:
        if host_id.strip():
            rows = conn.execute(
                """
                SELECT timestamp, host_id, load_1m, mem_percent, disk_percent, containers, status, summary
                FROM metric_snapshots
                WHERE host_id = ? AND timestamp >= ?
                ORDER BY timestamp DESC
                LIMIT ?
                """,
                (host_id.strip(), since, limit),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT timestamp, host_id, load_1m, mem_percent, disk_percent, containers, status, summary
                FROM metric_snapshots
                WHERE timestamp >= ?
                ORDER BY timestamp DESC
                LIMIT ?
                """,
                (since, limit),
            ).fetchall()
    result = [dict(r) for r in rows]
    result.reverse()
    return result


# ============================================================================
# 多会话持久化（chat_sessions）
# ============================================================================

def create_chat_session(title: str = "New Session") -> dict:
    sid = uuid.uuid4().hex[:12]
    now = datetime.now().astimezone().isoformat(timespec="seconds")
    empty_usage = {"prompt_tokens": 0, "completion_tokens": 0, "cached_tokens": 0, "total_tokens": 0}
    with _get_conn() as conn:
        conn.execute(
            """
            INSERT INTO chat_sessions (id, title, llm_messages, ui_messages, usage_json, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (sid, title, "[]", "[]", json.dumps(empty_usage), now, now),
        )
        conn.commit()
    return {
        "id": sid,
        "title": title,
        "created_at": now,
        "updated_at": now,
        "usage": empty_usage,
        "message_count": 0,
    }


def list_chat_sessions(limit: int = 50) -> list[dict]:
    with _get_conn() as conn:
        rows = conn.execute(
            """
            SELECT id, title, ui_messages, usage_json, created_at, updated_at
            FROM chat_sessions
            ORDER BY updated_at DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
    items = []
    for r in rows:
        try:
            ui_msgs = json.loads(r["ui_messages"])
            usage = json.loads(r["usage_json"])
        except Exception:
            ui_msgs = []
            usage = {"prompt_tokens": 0, "completion_tokens": 0, "cached_tokens": 0, "total_tokens": 0}
        items.append(
            {
                "id": r["id"],
                "title": r["title"],
                "created_at": r["created_at"],
                "updated_at": r["updated_at"],
                "usage": usage,
                "message_count": len(ui_msgs),
            }
        )
    return items


def get_chat_session(session_id: str) -> dict | None:
    with _get_conn() as conn:
        row = conn.execute(
            """
            SELECT id, title, llm_messages, ui_messages, usage_json, created_at, updated_at
            FROM chat_sessions
            WHERE id = ?
            """,
            (session_id,),
        ).fetchone()
    if row is None:
        return None
    return {
        "id": row["id"],
        "title": row["title"],
        "llm_messages": json.loads(row["llm_messages"]),
        "ui_messages": json.loads(row["ui_messages"]),
        "usage": json.loads(row["usage_json"]),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def save_chat_session(
    session_id: str,
    title: str | None = None,
    llm_messages: list[dict] | None = None,
    ui_messages: list[dict] | None = None,
    usage: dict | None = None,
) -> None:
    existing = get_chat_session(session_id)
    if existing is None:
        return
    now = datetime.now().astimezone().isoformat(timespec="seconds")
    new_title = title if title is not None else existing["title"]
    new_llm = llm_messages if llm_messages is not None else existing["llm_messages"]
    new_ui = ui_messages if ui_messages is not None else existing["ui_messages"]
    new_usage = usage if usage is not None else existing["usage"]
    with _get_conn() as conn:
        conn.execute(
            """
            UPDATE chat_sessions
            SET title = ?, llm_messages = ?, ui_messages = ?, usage_json = ?, updated_at = ?
            WHERE id = ?
            """,
            (
                new_title,
                json.dumps(new_llm, ensure_ascii=False),
                json.dumps(new_ui, ensure_ascii=False),
                json.dumps(new_usage, ensure_ascii=False),
                now,
                session_id,
            ),
        )
        conn.commit()


def delete_chat_session(session_id: str) -> bool:
    with _get_conn() as conn:
        cur = conn.execute("DELETE FROM chat_sessions WHERE id = ?", (session_id,))
        conn.commit()
        return cur.rowcount > 0
