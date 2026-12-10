"""
告警推送模块：支持飞书、钉钉、企业微信和通用 JSON Webhook（纯标准库实现，无额外依赖）。
"""

import json
import urllib.error
import urllib.request

from ops_agent.config import AppSettings


def send_webhook_notification(settings: AppSettings, title: str, markdown_body: str) -> tuple[bool, str]:
    """
    发送巡检告警/报告到配置的 Webhook。
    未配置 NOTIFY_WEBHOOK_URL 时返回 (False, 提示信息)，不会抛异常中断巡检。
    """
    url = settings.notify_webhook_url
    if not url:
        return False, "未配置 NOTIFY_WEBHOOK_URL，跳过远程推送（仅终端展示）。"

    platform = settings.notify_platform
    if platform == "feishu":
        payload = {
            "msg_type": "interactive",
            "card": {
                "header": {
                    "title": {"tag": "plain_text", "content": title},
                    "template": "red" if "🔴" in title else ("orange" if "🟡" in title else "green"),
                },
                "elements": [{"tag": "markdown", "content": markdown_body}],
            },
        }
    elif platform == "dingtalk":
        payload = {
            "msg_type": "markdown",
            "markdown": {"title": title, "text": f"### {title}\n\n{markdown_body}"},
        }
    elif platform == "wecom":
        payload = {
            "msgtype": "markdown",
            "markdown": {"content": f"### {title}\n\n{markdown_body}"},
        }
    else:
        payload = {"title": title, "content": markdown_body}

    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json; charset=utf-8"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            body = resp.read().decode("utf-8", errors="replace")
            return True, f"推送成功 ({platform}, HTTP {resp.status}): {body[:120]}"
    except urllib.error.URLError as e:
        return False, f"推送失败 ({platform}): {e}"
