"""
操作审计日志模块：记录每次 MCP 工具调用的时间、主机、参数、审批状态、耗时和结果摘要。

并发与轮转保证（全部仅使用标准库）：
- 进程内用线程锁串行化，跨进程用文件锁互斥（POSIX 用 fcntl.flock，Windows 用
  msvcrt.locking），确保任何时刻只有一次"检查轮转 + 追加写"，每条记录都是
  完整的一行，不会交错损坏；
- 轮转检查在锁内完成：主文件超过大小上限时滚动为 audit.jsonl.1 ... audit.jsonl.5
  （最多保留 5 份），新记录写入全新的主文件；
- 读取端对损坏行容错：跳过无法解析的行并记录告警计数，不影响其余有效记录返回。
"""

import json
import logging
import os
import threading
from collections import deque
from datetime import datetime
from pathlib import Path

from ops_agent.redactor import redact_secrets

from ops_agent.config import AUDIT_LOG_PATH

logger = logging.getLogger(__name__)

# 轮转阈值：默认 10 MB。可通过 write_audit_log(max_bytes=...) 参数覆盖，
# 也可在测试中补丁本常量（调用时才读取）。<= 0 表示关闭轮转。
AUDIT_MAX_BYTES = 10 * 1024 * 1024
# 最多保留的轮转备份份数（audit.jsonl.1 ... audit.jsonl.5）。
AUDIT_MAX_BACKUPS = 5

# 进程内写锁：多线程并发写时串行化（跨进程互斥见 _FileLock）。
_write_lock = threading.Lock()


if os.name == "posix":
    import fcntl

    def _lock_handle(handle) -> None:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)

    def _unlock_handle(handle) -> None:
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
else:
    import msvcrt

    def _lock_handle(handle) -> None:
        # 以文件头第 1 个字节作为互斥信号；已被其他进程持有时会阻塞重试。
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)

    def _unlock_handle(handle) -> None:
        handle.seek(0)
        try:
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        except OSError:
            pass  # 句柄即将关闭，锁随句柄自动释放。


class _FileLock:
    """跨进程互斥：锁专用 .lock 文件而不是数据文件本身。

    数据文件在轮转时会被重命名，而 Windows 不允许重命名仍被本进程打开的
    文件，因此用一把独立、永不重命名的锁文件串行化"检查轮转 + 追加写"
    整个临界区。
    """

    def __init__(self, path: Path):
        self._path = Path(str(path) + ".lock")
        self._handle = None

    def __enter__(self) -> "_FileLock":
        self._handle = open(self._path, "a+b")
        try:
            _lock_handle(self._handle)
        except OSError:
            self._handle.close()
            self._handle = None
            raise
        return self

    def __exit__(self, *exc) -> bool:
        handle, self._handle = self._handle, None
        if handle is not None:
            try:
                _unlock_handle(handle)
            finally:
                handle.close()
        return False


def _backup_path(path: Path, index: int) -> Path:
    return path.with_name(f"{path.name}.{index}")


def _rotate_if_needed(path: Path, max_bytes: int) -> None:
    """在持有锁的前提下按大小滚动日志；轮转后新记录写入全新的主文件。"""
    if max_bytes is not None and max_bytes <= 0:
        return
    try:
        if not path.exists() or path.stat().st_size <= max_bytes:
            return
    except FileNotFoundError:
        return
    oldest = _backup_path(path, AUDIT_MAX_BACKUPS)
    try:
        oldest.unlink()
    except FileNotFoundError:
        pass
    for index in range(AUDIT_MAX_BACKUPS - 1, 0, -1):
        source = _backup_path(path, index)
        if source.exists():
            source.replace(_backup_path(path, index + 1))
    path.replace(_backup_path(path, 1))


def write_audit_log(
    model: str,
    tool_name: str,
    args: dict,
    sensitive: bool,
    approved: bool,
    duration_ms: int,
    result_preview: str,
    event: str = "tool_returned",
    *,
    path: Path | None = None,
    max_bytes: int | None = None,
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
    target = Path(path) if path is not None else AUDIT_LOG_PATH
    limit = AUDIT_MAX_BYTES if max_bytes is None else max_bytes
    line = json.dumps(record, ensure_ascii=False) + "\n"
    # 先线程锁、再跨进程文件锁；轮转检查与追加写同处于锁内，
    # 保证一次只写一个完整行，且轮转不会与其他进程的写入交错。
    with _write_lock, _FileLock(target):
        _rotate_if_needed(target, limit)
        with target.open("a", encoding="utf-8") as stream:
            stream.write(line)
            stream.flush()


def read_recent_audit_logs(count: int = 10, *, path: Path | None = None) -> list[dict]:
    target = Path(path) if path is not None else AUDIT_LOG_PATH
    if not target.exists() or count <= 0:
        return []
    with target.open(encoding="utf-8") as stream:
        lines = deque(stream, maxlen=count)
    records: list[dict] = []
    skipped = 0
    for line in lines:
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except ValueError:  # 包括 json.JSONDecodeError：跳过损坏行，不影响其余记录
            skipped += 1
            continue
        if isinstance(record, dict):
            records.append(record)
        else:
            skipped += 1
    if skipped:
        logger.warning("审计日志 %s 中跳过 %d 行损坏记录", target.name, skipped)
    return records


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
