"""
运维记忆自进化模块（Runbook Memory）：
把每次排障沉淀下来的「现象 -> 根因 -> 解决方案」持久化到 memory/runbooks.json，
下次遇到相似问题时自动检索复用，让 Agent 越用越懂你的服务器和业务。
"""

import json
import os
import tempfile
from functools import wraps
from ops_agent.redactor import redact_secrets
from datetime import datetime
from pathlib import Path

from pydantic import BaseModel, Field

from ops_agent.config import PROJECT_ROOT

MEMORY_DIR = PROJECT_ROOT / "memory"
RUNBOOKS_PATH = MEMORY_DIR / "runbooks.json"


class RunbookEntry(BaseModel):
    id: str
    title: str = Field(description="简短标题，如 'caddy 502 连接 china-birth-atlas 拒绝'")
    host: str = Field(default="all", description="适用主机 ID 或 'all'")
    symptoms: str = Field(description="故障现象或报错关键词")
    root_cause: str = Field(description="排查确认的根本原因")
    solution: str = Field(description="已验证有效的处理/排查方案")
    updated_at: str = Field(default_factory=lambda: datetime.now().astimezone().isoformat(timespec="seconds"))


def load_runbooks() -> list[RunbookEntry]:
    if not RUNBOOKS_PATH.exists():
        return []
    raw = json.loads(RUNBOOKS_PATH.read_text(encoding="utf-8"))
    return [RunbookEntry(**item) for item in raw]


def _save_all(entries: list[RunbookEntry]) -> None:
    MEMORY_DIR.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=MEMORY_DIR, delete=False) as tmp:
        path = Path(tmp.name)
    try:
        path.write_text(json.dumps([e.model_dump() for e in entries], ensure_ascii=False,
                                   indent=2), encoding="utf-8")
        os.replace(path, RUNBOOKS_PATH)
    finally:
        path.unlink(missing_ok=True)


def _serialized(fn):
    @wraps(fn)
    def write(*args, **kwargs):
        MEMORY_DIR.mkdir(parents=True, exist_ok=True)
        with RUNBOOKS_PATH.with_suffix(".lock").open("a+b") as lock:
            lock.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
            else:
                import fcntl
                fcntl.flock(lock, fcntl.LOCK_EX)
            return fn(*args, **kwargs)
    return write


@_serialized
def upsert_runbook(
    title: str,
    symptoms: str,
    root_cause: str,
    solution: str,
    host: str = "all",
) -> RunbookEntry:
    """保存或更新一条运维经验（标题相同则自动覆盖更新，避免重复堆积）。"""
    entries = load_runbooks()
    title, symptoms, root_cause, solution, host = map(
        redact_secrets, (title, symptoms, root_cause, solution, host)
    )
    now_str = datetime.now().astimezone().isoformat(timespec="seconds")

    for idx, item in enumerate(entries):
        if item.title.strip().lower() == title.strip().lower():
            updated = RunbookEntry(
                id=item.id,
                title=title.strip(),
                host=host.strip() or "all",
                symptoms=symptoms.strip(),
                root_cause=root_cause.strip(),
                solution=solution.strip(),
                updated_at=now_str,
            )
            entries[idx] = updated
            _save_all(entries)
            return updated

    numbers = (e.id[3:] for e in entries if e.id.startswith("RB-"))
    next_id = max((int(n) for n in numbers if n.isdecimal()), default=0) + 1
    new_id = f"RB-{next_id:03d}"
    entry = RunbookEntry(
        id=new_id,
        title=title.strip(),
        host=host.strip() or "all",
        symptoms=symptoms.strip(),
        root_cause=root_cause.strip(),
        solution=solution.strip(),
        updated_at=now_str,
    )
    entries.append(entry)
    _save_all(entries)
    return entry


def search_runbooks(query: str = "", limit: int = 5) -> list[RunbookEntry]:
    """按关键词相关性检索运维经验库；query 为空时返回最近的几条经验。"""
    entries = load_runbooks()
    if not query.strip():
        return entries[-limit:]

    terms = [t.lower() for t in query.strip().split() if t]
    scored: list[tuple[int, RunbookEntry]] = []
    for e in entries:
        haystack = f"{e.title} {e.host} {e.symptoms} {e.root_cause} {e.solution}".lower()
        score = sum(1 for t in terms if t in haystack)
        if score > 0:
            scored.append((score, e))

    scored.sort(key=lambda pair: pair[0], reverse=True)
    return [e for _, e in scored[:limit]]


@_serialized
def delete_runbook(runbook_id: str) -> bool:
    """按 ID 删除指定运维经验。"""
    entries = load_runbooks()
    remaining = [e for e in entries if e.id != runbook_id]
    if len(remaining) == len(entries):
        return False
    _save_all(remaining)
    return True
