"""Joint analysis of a single hardware and OS snapshot."""
import json
from ops_agent.hardware_probe import PROBE_COMMAND, parse


def findings(data):
    notes = []
    system = data["system"]
    if data["cpu"].get("peak_c", 0) >= 85:
        if system.get("cpu_busy_pct", 0) >= 80:
            notes.append("CPU 高温且繁忙，使用 list_processes 和 check_docker_stats 定位高负载任务，复测温度。")
        else:
            notes.append("CPU 温度偏高，检查散热并持续采样，当前数据不能确认降频。")
    waiting = system.get("iowait_pct", 0) >= 10
    if waiting:
        notes.append("系统 I/O 等待偏高，建议按设备复查 iostat 和应用延迟。")
    for disk in data["disks"]:
        if "device" not in disk:
            continue
        name = disk["device"]
        if disk.get("passed") is False or disk.get("critical_warning"):
            notes.append(f"{name} SMART 失败或 NVMe 关键告警，优先核实备份并检查设备。")
            if waiting:
                notes.append(f"{name} 告警与系统 I/O 等待同时出现，需核实业务数据卷映射，尚不能确定因果。")
        if disk.get("media_errors"):
            notes.append(f"{name} 存在历史介质错误，检查计数是否增长。")
        if (disk.get("used_pct") or 0) >= 90:
            notes.append(f"{name} NVMe 估算寿命消耗达到 90% 或以上，评估更换计划。")
    for gpu in data["gpu"]:
        if "index" not in gpu:
            continue
        name = f"GPU {gpu['index']}"
        if (gpu.get("temp_c") or 0) >= 85:
            busy = "且利用率高" if (gpu.get("util_pct") or 0) >= 90 else ""
            notes.append(f"{name} 温度偏高{busy}，检查散热和驱动降频记录。")
        if gpu.get("total_mib") and (gpu.get("used_mib") or 0) >= .95 * gpu["total_mib"]:
            notes.append(f"{name} 显存占用达到 95% 或以上，核对推理并发和应用 OOM 日志。")
    return notes


def report(host, result):
    if not result["ok"]:
        error = result.get("error") or "远端 shell 探针执行失败"
        return json.dumps({"host": host, "error": error}, ensure_ascii=False)
    try:
        data = parse(result["stdout"])
        notes = findings(data)
    except (KeyError, ValueError, IndexError, TypeError, AttributeError):
        return json.dumps({"host": host, "error": "采集结果不完整或格式异常"}, ensure_ascii=False)
    coverage = []
    if data["cpu"].get("error"):
        coverage.append("系统未公开可读的 CPU 温度传感器。")
    if any(d.get("error") or d.get("skipped") for d in data["disks"]):
        coverage.append("部分磁盘缺少 SMART 结果，容量和在线状态不能证明健康。")
    if any(g.get("error") for g in data["gpu"]):
        coverage.append("未取得完整显卡驱动数据，仅展示系统可见指标。")
    if data["system"].get("error"):
        coverage.append("未取得系统 CPU 采样。")
    return json.dumps({"host": host, "snapshot": data, "findings": notes, "limitations": coverage}, ensure_ascii=False)
