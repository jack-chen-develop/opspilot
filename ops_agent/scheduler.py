"""
定时巡检与结构化报告模块：
1. 调用 OpsAgent 对一台或多台主机执行巡检（非交互模式自动拒绝一切敏感变更，保证绝对安全）。
2. 用 Pydantic 结构化输出解析巡检结果（GREEN / YELLOW / RED），避免靠正则判断告警级别。
3. 仅当存在异常（YELLOW/RED）或开启 NOTIFY_ALWAYS=true 时触发 Webhook 推送。
4. 支持单次运行（inspect）与内置定时循环（schedule --interval / --daily）。
"""

import asyncio
import json
from datetime import datetime, timedelta
from typing import Literal

from openai import AsyncOpenAI
from pydantic import BaseModel, Field

from ops_agent.agent import OpsAgent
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


async def _structure_report(
    client: AsyncOpenAI,
    model: str,
    host_id: str,
    raw_report: str,
) -> HostInspectionReport:
    """用 Pydantic + JSON 模式把巡检自然语言报告转为强类型对象。"""
    schema_json = json.dumps(HostInspectionReport.model_json_schema(), ensure_ascii=False, indent=2)
    resp = await client.chat.completions.create(
        model=model,
        messages=[
            {
                "role": "system",
                "content": (
                    "请把下面这份运维巡检报告提取为严格的 JSON，不要输出任何额外文字。\n"
                    f"必须严格符合以下 JSON Schema：\n{schema_json}"
                ),
            },
            {
                "role": "user",
                "content": f"主机 ID: {host_id}\n\n巡检报告原文：\n{raw_report}",
            },
        ],
        response_format={"type": "json_object"},
        temperature=0.1,
        extra_body={"thinking": {"type": "disabled"}},
    )
    raw_json = resp.choices[0].message.content or "{}"
    return HostInspectionReport.model_validate_json(raw_json)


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

    reports: list[HostInspectionReport] = []

    # 定时/无人值守巡检默认自动拒绝一切敏感变更，确保绝对安全
    async with OpsAgent(
        settings=settings,
        approval_callback=lambda name, args: False,
        enable_thinking=False,
        verbose=verbose,
    ) as agent:
        for cfg in targets:
            print(f"\n{'=' * 60}")
            print(f"正在巡检主机：{cfg.host_id} ({cfg.hostname}) - {cfg.description}")
            print("=" * 60)
            agent.reset_conversation()
            prompt = await agent.get_inspection_prompt(host=cfg.host_id)
            turn = await agent.ask(prompt)
            report = await _structure_report(agent.client, agent.model, cfg.host_id, turn.answer)
            reports.append(report)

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
