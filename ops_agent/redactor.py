"""
日志与命令输出自动脱敏中间件（Secret / PII Redaction）：
在远程 SSH 输出送往大模型之前，自动将私钥、API Key、Bearer Token、连接串密码和常见密钥键值替换为 [REDACTED]，
从源头防止生产机敏感凭据泄露给外部模型接口。
"""

import re

_REDACTION_RULES: list[tuple[re.Pattern[str], str]] = [
    # 1. PEM 私钥块
    (
        re.compile(
            r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----",
            re.MULTILINE,
        ),
        "[REDACTED_PRIVATE_KEY]",
    ),
    # 2. 数据库/缓存连接串中的密码（如 mysql://root:secret@host:3306）
    (
        re.compile(r"((?:mysql|postgres|postgresql|mongodb|redis|amqp|http|https)://[^:/@\s]*:)([^@\s]+)(@)", re.IGNORECASE),
        r"\1[REDACTED]\3",
    ),
    # 3. Bearer Token / JWT
    (
        re.compile(r"\b(Bearer\s+)[A-Za-z0-9._\-]{16,}\b", re.IGNORECASE),
        r"\1[REDACTED_TOKEN]",
    ),
    # 4. 常见平台 API Key（sk-..., ghp_..., AKIA...）
    (
        re.compile(r"\b(?:sk-[A-Za-z0-9_\-]{16,}|ghp_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16})\b"),
        "[REDACTED_API_KEY]",
    ),
    # 5. 常见环境变量/配置键值（password=xxx, api_key: xxx, secret=xxx 等）
    (
        re.compile(
            r"(?i)(\b(?:password|passwd|pwd|secret|api_key|apikey|access_token|auth_token|private_key|mysql_root_password|redis_password)\b\s*[:=]\s*['\"]?)([^\s'\",;}{]+)"
        ),
        r"\1[REDACTED]",
    ),
]


def redact_secrets(text: str) -> str:
    """对文本执行全量正则脱敏，返回安全可发往大模型的文本。"""
    if not text:
        return text
    cleaned = text
    for pattern, replacement in _REDACTION_RULES:
        cleaned = pattern.sub(replacement, cleaned)
    return cleaned
