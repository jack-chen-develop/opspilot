"""
多 AI 供应商配置中心（config/providers.json）：
- 支持配置多个 OpenAI 兼容模型（GLM / DeepSeek / Qwen / Ollama / 自定义）
- 支持热切换主模型与单独指定「上下文压缩小模型」
- API Key 返回给前端时强制脱敏（仅展示首尾字符），保护凭据安全
"""

import json
import os
from pathlib import Path

from pydantic import BaseModel, Field, field_validator
from urllib.parse import urlsplit

from ops_agent.credentials import seal, unseal, write_config

from ops_agent.config import PROJECT_ROOT, load_settings

PROVIDERS_CONFIG_PATH = PROJECT_ROOT / "config" / "providers.json"


def validate_endpoint(value):
    url = urlsplit(value)
    local = url.hostname in {"localhost", "127.0.0.1", "::1"}
    if (not url.hostname or url.username is not None or url.query or url.fragment
            or chr(92) in value or any(c.isspace() for c in value)
            or not (url.scheme == "https" or (local and url.scheme == "http"))):
        raise ValueError("Invalid model endpoint")
    return value


class ProviderConfig(BaseModel):
    id: str
    name: str
    base_url: str
    api_key: str = Field(default="", repr=False)
    api_key_env: str = ""
    model: str

    _endpoint = field_validator("base_url")(validate_endpoint)

    def resolve_api_key(self) -> str:
        if self.api_key.strip():
            return self.api_key.strip()
        if self.api_key_env.strip():
            return os.getenv(self.api_key_env.strip(), "").strip()
        return ""

    def masked_api_key(self) -> str:
        key = self.resolve_api_key()
        if not key:
            return ""
        if len(key) <= 8:
            return "****"
        return f"{key[:4]}****{key[-4:]}"


class ProvidersStore(BaseModel):
    active_provider: str
    compact_provider: str = ""
    auto_compact_enabled: bool = True
    auto_compact_threshold: int = 14
    providers: dict[str, ProviderConfig] = Field(default_factory=dict)

    def get_active(self) -> ProviderConfig:
        if self.active_provider in self.providers:
            return self.providers[self.active_provider]
        if self.providers:
            return next(iter(self.providers.values()))
        raise ValueError("未配置任何 AI 模型供应商")

    def get_compact(self) -> ProviderConfig:
        if self.compact_provider and self.compact_provider in self.providers:
            return self.providers[self.compact_provider]
        return self.get_active()


def _bootstrap_default_store() -> ProvidersStore:
    """首次启动时，自动从 .env 初始化默认供应商配置，实现无痛平滑迁移。"""
    settings = load_settings()
    default_id = "default"
    default_name = f"Default ({settings.openai_model or 'LLM'})"
    providers: dict[str, ProviderConfig] = {
        default_id: ProviderConfig(
            id=default_id,
            name=default_name,
            base_url=settings.openai_base_url or "https://open.bigmodel.cn/api/coding/paas/v4",
            api_key="",
            api_key_env="OPENAI_API_KEY" if settings.openai_base_url else "",
            model=settings.openai_model or "glm-5.3-flash",
        )
    }
    # 如果是智谱 Coding Plan，自动附带 GLM-5.4 备选方便一键热切换
    if "bigmodel.cn/api/coding" in (settings.openai_base_url or "") and settings.openai_model != "glm-5.4":
        providers["zhipu-5.4"] = ProviderConfig(
            id="zhipu-5.4",
            name="Zhipu GLM-5.4",
            base_url=settings.openai_base_url,
            api_key="",
            api_key_env="OPENAI_API_KEY",
            model="glm-5.4",
        )
    store = ProvidersStore(
        active_provider=default_id,
        compact_provider=default_id,
        auto_compact_enabled=True,
        auto_compact_threshold=14,
        providers=providers,
    )
    save_providers_store(store)
    return store


def load_providers_store() -> ProvidersStore:
    if not PROVIDERS_CONFIG_PATH.exists():
        return _bootstrap_default_store()
    raw = json.loads(PROVIDERS_CONFIG_PATH.read_text(encoding="utf-8"))
    providers: dict[str, ProviderConfig] = {}
    for pid, data in raw.get("providers", {}).items():
        providers[pid] = ProviderConfig(id=pid, **unseal(data, "api_key", f"providers:{pid}"))
    active = raw.get("active_provider") or next(iter(providers.keys()), "")
    return ProvidersStore(
        active_provider=active,
        compact_provider=raw.get("compact_provider", active),
        auto_compact_enabled=bool(raw.get("auto_compact_enabled", True)),
        auto_compact_threshold=int(raw.get("auto_compact_threshold", 14)),
        providers=providers,
    )


def save_providers_store(store: ProvidersStore) -> None:
    serialized = {
        "active_provider": store.active_provider,
        "compact_provider": store.compact_provider,
        "auto_compact_enabled": store.auto_compact_enabled,
        "auto_compact_threshold": store.auto_compact_threshold,
        "providers": {
            pid: {
                "name": p.name,
                "base_url": p.base_url,
                "api_key_encrypted": seal(p.api_key, f"providers:{pid}"),
                "api_key_env": p.api_key_env,
                "model": p.model,
            }
            for pid, p in store.providers.items()
        },
    }
    write_config(PROVIDERS_CONFIG_PATH, serialized)
