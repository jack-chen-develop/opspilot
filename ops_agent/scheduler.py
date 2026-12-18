"""Local Linux health checks and scheduled webhook reports."""
import asyncio
import math
from datetime import datetime, timedelta
from typing import Literal

from ops_agent.ssh_pool import ssh_pool
from ops_agent.storage import record_metric_snapshot
from ops_agent.costs import record
from pydantic import BaseModel, Field


from ops_agent.config import AppSettings, load_inventory, load_settings
from ops_agent.notifier import send_webhook_notification


class HostInspectionReport(BaseModel):
    host_id: str = Field(description="被巡检的主机 ID")
    status: Literal["GREEN", "YELLOW", "RED"] = Field(
        description="总体健康等级：GREEN 正常 / YELLOW 需关注 / RED 严重告警"
    )
    summary: str = Field(description="一句话概括当前主机健康状态")
    alerts: list[str] = Field(default_factory=list, description="发现的告警或关注项列表，无则为空列表")
    recommendations: list[str] = Field(default_factory=list, description="具体建议动作列表")


STATUS_BADGE = {"GREEN": "🟢 正常", "YELLOW": "🟡 关注", "RED": "🔴 告警"}


PROBE = """
export LC_ALL=C
awk '{print $1}' /proc/loadavg
getconf _NPROCESSORS_ONLN
awk '/^MemTotal:/{t=$2} /^MemAvailable:/{a=$2} END{if(t && a!="") print 100*(1-a/t)}' /proc/meminfo
df -P / | awk 'NR==2 {print $5}'
if command -v docker >/dev/null; then
  rows=$(docker ps -a --format '{{.Status}}') || exit 1
  printf '%s\\n' "$rows" | awk 'NF{n++; if(/^Up / && !/unhealthy/) h++} END{print h+0 "/" n+0}'
else echo NO_DOCKER; fi
"""


async def inspect_local(cfg):
    res = await asyncio.to_thread(ssh_pool.exec_command, cfg, PROBE, 15)
    try:
        if not res.get("ok"):
            raise ValueError
        load, cores, mem, disk, containers = res["stdout"].splitlines()
        load, cores, mem, disk = float(load), int(cores), float(mem), float(disk.rstrip("%"))
        if containers != "NO_DOCKER":
            healthy, total = map(int, containers.split("/"))
            if not 0 <= healthy <= total:
                raise ValueError
        if not (math.isfinite(load) and load >= 0 and cores > 0 and 0 <= mem <= 100 and 0 <= disk <= 100):
            raise ValueError
    except (ValueError, KeyError):
        return HostInspectionReport(host_id=cfg.host_id, status="RED", summary="采集失败，无法判断健康状态",
                                    alerts=["SSH 或指标不可用"], recommendations=["检查连接、系统命令及 Docker 权限"])
    alerts = []
    status = "GREEN"
    for label, value in (("每核负载", load / cores * 100), ("内存", mem), ("根分区", disk)):
        if value >= 80:
            alerts.append(f"{label} {value:.1f}%")
            if value >= 95:
                status = "RED"
    if containers == "NO_DOCKER":
        containers = "未安装"
    elif healthy < total:
        alerts.append("存在非运行或不健康容器，请核对预期状态")
    if alerts and status == "GREEN":
        status = "YELLOW"
    summary = f"1 分钟负载 {load:g} / {cores} 核 · 内存 {mem:.1f}% · 根分区 {disk:g}% · Docker {containers}"
    record_metric_snapshot(cfg.host_id, load, mem, disk, containers, status, summary)
    record("local")
    return HostInspectionReport(host_id=cfg.host_id, status=status, summary=summary, alerts=alerts,
                                recommendations=["请对异常项执行专项诊断"] if alerts else [])


def format_notification_markdown(reports: list[HostInspectionReport]) -> tuple[str, str]:
    severities = [r.status for r in reports]
    if "RED" in severities:
        overall = "🔴 告警"
    elif "YELLOW" in severities:
        overall = "🟡 关注"
    else:
        overall = "🟢 正常"

    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
    title = f"[日常巡检 {overall}] {len(reports)} 台主机报告 ({now_str})"

    lines: list[str] = []
    for r in reports:
        lines.append(f"**主机 `{r.host_id}`：{STATUS_BADGE[r.status]}**")
        lines.append(f"- 摘要：{r.summary}")
        if r.alerts:
            lines.append("- 风险/关注项：")
            for a in r.alerts:
                lines.append(f"  - {a}")
        if r.recommendations:
            lines.append("- 建议动作：")
            for rec in r.recommendations[:3]:
                lines.append(f"  - {rec}")
        lines.append("")
    return title, "\n".join(lines).strip()


async def run_inspection_once(
    host_id: str = "",
    notify: bool = True,
    verbose: bool = True,
) -> list[HostInspectionReport]:
    """对指定主机（或全部已启用主机）执行一次完整巡检并返回结构化报告。"""
    settings: AppSettings = load_settings()
    inventory = load_inventory()

    if host_id:
        targets = [inventory.get_host(host_id)]
    else:
        targets = inventory.enabled_hosts()

    if not targets:
        print("没有已启用的巡检主机，请检查 config/hosts.json。")
        return []

    reports = [await inspect_local(cfg) for cfg in targets]

    title, md_body = format_notification_markdown(reports)
    print("\n" + "=" * 60)
    print("【结构化巡检汇总】")
    print(title)
    print("-" * 60)
    print(md_body)
    print("=" * 60)

    has_issue = any(r.status in {"YELLOW", "RED"} for r in reports)
    if notify:
        if has_issue or settings.notify_always:
            ok, msg = send_webhook_notification(settings, title, md_body)
            print(f"[推送结果] {msg}")
        else:
            print("[推送结果] 所有主机状态均为 GREEN，静默跳过推送（设置 NOTIFY_ALWAYS=true 可强制每次推送）。")

    return reports


async def run_scheduler(
    interval_minutes: int | None = None,
    daily_time: str | None = None,
    host_id: str = "",
) -> None:
    """内置轻量定时巡检循环（支持按间隔分钟或每天固定 HH:MM 触发）。"""
    if not interval_minutes and not daily_time:
        interval_minutes = 60

    print("=" * 60)
    if daily_time:
        print(f"定时巡检守护已启动：每天 {daily_time} 自动巡检并推送告警（Ctrl+C 退出）")
    else:
        print(f"定时巡检守护已启动：每 {interval_minutes} 分钟自动巡检并推送告警（Ctrl+C 退出）")
    print("=" * 60)

    while True:
        if daily_time:
            hour, minute = map(int, daily_time.split(":"))
            now = datetime.now()
            next_run = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
            if next_run <= now:
                next_run += timedelta(days=1)
            wait_sec = (next_run - now).total_seconds()
            print(f"\n[调度器] 下次巡检时间：{next_run.strftime('%Y-%m-%d %H:%M:%S')}（等待 {int(wait_sec)} 秒）")
            await asyncio.sleep(wait_sec)
            await run_inspection_once(host_id=host_id, notify=True, verbose=False)
        else:
            await run_inspection_once(host_id=host_id, notify=True, verbose=False)
            assert interval_minutes is not None
            next_run = datetime.now() + timedelta(minutes=interval_minutes)
            print(f"\n[调度器] 下次巡检时间：{next_run.strftime('%Y-%m-%d %H:%M:%S')}")
            await asyncio.sleep(interval_minutes * 60)
