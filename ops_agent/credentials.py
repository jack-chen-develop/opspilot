"""Authenticated encryption for credentials entered directly in the console."""

import json
import os
import tempfile
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken


class CredentialError(RuntimeError):
    """Public-safe message only. Never include secret values or file paths."""


def _cipher() -> Fernet:
    location = os.getenv("OPSPILOT_KEY_FILE", "").strip()
    if not location:
        raise CredentialError("请配置 OPSPILOT_KEY_FILE，或使用环境变量引用凭据。")
    try:
        path = Path(location).expanduser()
        if not path.is_absolute():
            raise CredentialError("凭据密钥文件必须使用绝对路径。")
        if os.name == "posix" and path.stat().st_mode & 0o077:
            raise CredentialError("请将凭据密钥文件设为仅所有者可读写。")
        return Fernet(path.read_bytes().strip())
    except (OSError, ValueError):
        raise CredentialError("无法读取有效的凭据密钥文件。") from None


def seal(value: str, purpose: str) -> str:
    if not value:
        return ""
    payload = json.dumps([purpose, value]).encode()
    return _cipher().encrypt(payload).decode("ascii")


def unseal(record: dict, field: str, purpose: str) -> dict:
    data = record.copy()
    token = data.pop(field + "_encrypted", "")
    if token:
        try:
            label, secret = json.loads(_cipher().decrypt(token.encode("ascii")))
            if label != purpose or not isinstance(secret, str):
                raise InvalidToken
        except (InvalidToken, ValueError, TypeError, AttributeError):
            raise CredentialError("凭据解密失败，请检查原密钥及配置完整性。") from None
        data[field] = secret
    return data


def write_config(path: Path, document: dict) -> None:
    """Replace only after the complete encrypted configuration is on disk."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = tempfile.NamedTemporaryFile(dir=path.parent, delete=False, mode="w", encoding="utf8")
    try:
        with tmp:
            json.dump(document, tmp, ensure_ascii=False, indent=2)
        Path(tmp.name).replace(path)
    finally:
        Path(tmp.name).unlink(missing_ok=True)
