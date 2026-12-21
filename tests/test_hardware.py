import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from ops_agent import hardware, hardware_probe as probe


def sample(rows):
    return probe.parse("opspilot-1\n" + rows + "\nend 0")


class HardwareTests(unittest.TestCase):
    # 探测脚本依赖真实的 POSIX sh 语义；Git-for-Windows 的 sh.exe 在 Windows 上
    # 无法稳定执行该脚本（非代码缺陷），因此仅在 POSIX 平台运行本用例，
    # Linux CI 上仍然全量执行。
    @unittest.skipUnless(os.name == "posix", "requires a POSIX sh (Git-for-Windows sh.exe is unreliable)")
    def test_minimal_shell_no_optional_commands(self):
        shell = shutil.which("sh")
        if not shell:
            self.skipTest("requires sh")
        with tempfile.TemporaryDirectory() as tmp:
            for name, value in {
                "sys/class/hwmon/hwmon0/name": "coretemp",
                "sys/class/hwmon/hwmon0/temp1_input": "91000",
                "sys/block/sda/size": "2097152",
                "sys/block/sda/ro": "0",
                "sys/class/drm/card0/device/vendor": "0x1002",
                "sys/class/drm/card0/device/gpu_busy_percent": "61",
                "proc/stat": "cpu 1 2 3 4 5 6 7 8",
                "proc/loadavg": "1.20 1.10 1.00",
            }.items():
                path = Path(tmp) / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes((value + "\n").encode())
            script = probe.SCRIPT.replace("/sys/", "./sys/").replace("/proc/", "./proc/")
            script = script.replace("/usr/sbin:/usr/bin:/sbin:/bin", "/no-tools")
            script = script.replace("sleep 1", "echo 'cpu 91 2 3 14 5 6 7 8' > ./proc/stat")
            out = subprocess.check_output([str(shell), "-c", script], cwd=tmp, text=True)
        report = json.loads(hardware.report("lab", dict(ok=True, stdout=out)))
        data = report["snapshot"]
        self.assertEqual(data["cpu"]["peak_c"], 91)
        self.assertEqual(data["disks"][0]["size_gib"], 1)
        self.assertEqual(data["disks"][0]["error"], "smartctl_missing")
        self.assertEqual(data["gpu"][0]["util_pct"], 61)
        self.assertIn("list_processes", report["findings"][0])

    def test_smart_failure(self):
        data = sample("before cpu 0 0 0 0 0\nafter cpu 50 0 0 30 20\ndisk nvme0n1 200 0 live\nhealth FAILED!\nwear 98%\nerrors 1,200\nwarning 0x02")
        self.assertEqual(data["disks"][0]["media_errors"], 1200)
        self.assertFalse(data["disks"][0]["passed"])
        self.assertTrue(any("nvme0n1" in n and "I/O" in n for n in hardware.findings(data)))

    def test_gpu(self):
        data = sample("gpu 0, 88, 99, 990, 1000, 225.22\ngpu 1, N/A, N/A, 0, 0, [N/A]")
        self.assertIsNone(data["gpu"][1]["temp_c"])
        self.assertEqual(data["gpu"][0]["watts"], 225.22)
        self.assertEqual(len(hardware.findings(data)), 2)

    def test_permission_and_timeout(self):
        disks = sample("disk sda 1 0 live\nissue permission_or_device_unavailable\ndisk sdb 2 0 live")["disks"]
        self.assertIsNone(disks[0]["passed"])
        self.assertIn("timeout", disks[1]["error"])

    def test_partial_data(self):
        data = sample("disk sda 1 0 running\nhealth PASSED")
        self.assertTrue(data["disks"][0]["passed"])
        self.assertIn("error", data["cpu"])
        with self.assertRaises(ValueError):
            probe.parse("opspilot-1\ndisk sda 1 0 live")
