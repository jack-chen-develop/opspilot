"""审计日志模块测试：并发写入完整性、坏行容错与按大小轮转。"""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from ops_agent import audit

REPO_ROOT = Path(__file__).resolve().parents[1]


class AuditLogTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.path = self.dir / "audit.jsonl"
        patcher = patch.object(audit, "AUDIT_LOG_PATH", self.path)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _write(self, index: int, **kwargs):
        audit.write_audit_log(
            model=f"model-{index % 2}",
            tool_name="check_system_health",
            args={"host": "h1", "lines": index},
            sensitive=False,
            approved=True,
            duration_ms=index,
            result_preview=f"sample output {index}",
            **kwargs,
        )

    def _all_records(self):
        records = []
        paths = [self.path] + [self.dir / f"audit.jsonl.{i}" for i in range(1, audit.AUDIT_MAX_BACKUPS + 1)]
        for path in paths:
            if path.exists():
                for line in path.read_text(encoding="utf-8").splitlines():
                    if line.strip():
                        records.append(json.loads(line))
        return records

    def test_concurrent_threads_keep_every_line_intact(self):
        # 8 线程各写 200 条，共 1600 行；每行都必须是完整、可正常 json.loads 的记录。
        def worker(tid: int) -> None:
            for i in range(200):
                self._write(tid * 1000 + i)

        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(worker, range(8)))

        lines = [line for line in self.path.read_text(encoding="utf-8").splitlines() if line.strip()]
        self.assertEqual(len(lines), 1600)
        records = [json.loads(line) for line in lines]
        self.assertEqual(
            {r["duration_ms"] for r in records},
            {tid * 1000 + i for tid in range(8) for i in range(200)},
        )
        self.assertTrue(all(r["tool"] == "check_system_health" for r in records))

    def test_cross_process_lock_serializes_writes(self):
        # 2 个独立进程并发写同一文件，跨进程文件锁应保证每行完整可解析。
        code = (
            "import sys\n"
            f"sys.path.insert(0, {str(REPO_ROOT)!r})\n"
            "from ops_agent import audit\n"
            "path = sys.argv[1]\n"
            "for i in range(50):\n"
            "    audit.write_audit_log('m', 'check_system_health', {'host': 'h1', 'lines': i},"
            " False, True, i, 'ok', path=path)\n"
        )
        env = {**os.environ, "PYTHONPATH": str(REPO_ROOT)}
        procs = [subprocess.Popen([sys.executable, "-c", code, str(self.path)], env=env)
                 for _ in range(2)]
        for proc in procs:
            self.assertEqual(proc.wait(timeout=120), 0)

        lines = [line for line in self.path.read_text(encoding="utf-8").splitlines() if line.strip()]
        self.assertEqual(len(lines), 100)
        records = [json.loads(line) for line in lines]
        self.assertEqual(Counter(r["duration_ms"] for r in records), Counter({i: 2 for i in range(50)}))

    def test_read_skips_corrupt_lines(self):
        for i in range(3):
            self._write(i)
        with self.path.open("a", encoding="utf-8") as stream:
            stream.write("{bad 损坏行\n")   # 无效 JSON
            stream.write("[1, 2, 3]\n")     # 合法 JSON 但不是记录对象
        with self.assertLogs("ops_agent.audit", level="WARNING"):
            records = audit.read_recent_audit_logs(10)
        self.assertEqual(len(records), 3)
        self.assertTrue(all(r["tool"] == "check_system_health" for r in records))
        self.assertEqual(audit.read_recent_audit_logs(0), [])

    def test_read_recent_returns_latest_records(self):
        for i in range(8):
            self._write(i)
        recent = audit.read_recent_audit_logs(5)
        self.assertEqual([r["duration_ms"] for r in recent], [3, 4, 5, 6, 7])
        self.assertEqual(audit.read_recent_audit_logs(99)[0]["duration_ms"], 0)

    def test_rotation_by_size_keeps_records(self):
        # 轮转阈值设为 1 KB：写入超过阈值后滚动出 audit.jsonl.1，已有记录不丢失。
        written = 0
        while not (self.dir / "audit.jsonl.1").exists():
            self.assertLess(written, 40, "轮转阈值 1 KB 应在几十条内触发")
            self._write(written, max_bytes=1024)
            written += 1
        self.assertTrue((self.dir / "audit.jsonl.1").exists(), "写入超过 1 KB 后应生成 .1 轮转文件")
        records = self._all_records()
        self.assertEqual(len(records), written)
        self.assertEqual({r["duration_ms"] for r in records}, set(range(written)))
        # 轮转后最新记录位于全新的主文件中，读取端工作正常。
        latest = audit.read_recent_audit_logs(1)
        self.assertEqual(latest[0]["duration_ms"], written - 1)

    def test_rotation_retains_at_most_five_backups(self):
        # 反复写入触发多轮轮转，备份编号最多到 audit.jsonl.5。
        for i in range(80):
            self._write(i, max_bytes=1024)
        indexes = [int(p.name.rsplit(".", 1)[1])
                   for p in self.dir.glob("audit.jsonl.*")
                   if p.name.rsplit(".", 1)[1].isdigit()]
        self.assertTrue(indexes)
        self.assertLessEqual(max(indexes), audit.AUDIT_MAX_BACKUPS)
        self.assertFalse((self.dir / "audit.jsonl.6").exists())

    def test_rotation_disabled_when_threshold_not_positive(self):
        for i in range(6):
            self._write(i, max_bytes=0)
        self.assertFalse((self.dir / "audit.jsonl.1").exists())
        self.assertEqual(len(self._all_records()), 6)
