"""
统一配置中心：集中管理 LLM 配置、多主机清单（hosts.json）和告警推送配置。
"""

import json
import os
from pathlib import Path

from dotenv import load_dotenv
from pydantic import BaseModel, Field

from ops_agent.credentials import seal, unseal, write_config

PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(PROJECT_ROOT / ".env")

HOSTS_CONFIG_PATH = PROJECT_ROOT / "config" / "hosts.json"
AUDIT_LOG_PATH = PROJECT_ROOT / "audit.jsonl"


class HostConfig(BaseModel):
    host_id: str
    hostname: str
    port: int = 22
    user: str = "root"
    key_path: str = ""
    password: str = Field(default="", repr=False)
    password_env: str = ""
    description: str = ""
    allowed_log_dirs: list[str] = Field(default_factory=lambda: ["/var/log"])
    allowed_services: list[str] = Field(default_factory=lambda: ["docker", "nginx"])
    # 主机级附加危险命令黑名单（正则，可选）：在通用规则之上叠加生效
    blocked_command_patterns: list[str] = Field(default_factory=list)
    enabled: bool = True

    def resolve_password(self) -> str:
        """优先读取直接配置的密码，否则从环境变量读取。"""
        if self.password.strip():
            return self.password.strip()
        if self.password_env:
            return os.getenv(self.password_env, "").strip()
        return ""


class HostsInventory(BaseModel):
    default_host: str
    hosts: dict[str, HostConfig]

    def get_host(self, host_id: str = "") -> HostConfig:
        target = host_id.strip() or self.default_host
        if target not in self.hosts:
            available = sorted(k for k, v in self.hosts.items() if v.enabled)
            raise ValueError(f"未知主机 '{target}'。当前可用主机：{available}")
        cfg = self.hosts[target]
        if not cfg.enabled:
            raise ValueError(f"主机 '{target}' 当前已禁用（enabled=false）。")
        return cfg

    def enabled_hosts(self) -> list[HostConfig]:
        return [cfg for cfg in self.hosts.values() if cfg.enabled]


class AppSettings(BaseModel):
    openai_api_key: str = Field(default_factory=lambda: os.getenv("OPENAI_API_KEY", "").strip())
    openai_base_url: str = Field(default_factory=lambda: os.getenv("OPENAI_BASE_URL", "").strip())
    openai_model: str = Field(default_factory=lambda: os.getenv("OPENAI_MODEL", "").strip())

    # 定时巡检推送配置（支持 feishu / dingtalk / wecom / generic）
    notify_platform: str = Field(default_factory=lambda: os.getenv("NOTIFY_PLATFORM", "feishu").strip().lower())
    notify_webhook_url: str = Field(default_factory=lambda: os.getenv("NOTIFY_WEBHOOK_URL", "").strip())
    notify_always: bool = Field(
        default_factory=lambda: os.getenv("NOTIFY_ALWAYS", "false").strip().lower() in {"1", "true", "yes"}
    )


def load_settings() -> AppSettings:
    load_dotenv(PROJECT_ROOT / ".env", override=True)
    return AppSettings()


def load_inventory() -> HostsInventory:
    """加载多主机清单；如果 config/hosts.json 不存在，则回退兼容 .env 单主机配置。"""
    if HOSTS_CONFIG_PATH.exists():
        raw = json.loads(HOSTS_CONFIG_PATH.read_text(encoding="utf-8"))
        hosts: dict[str, HostConfig] = {}
        for hid, data in raw.get("hosts", {}).items():
            hosts[hid] = HostConfig(host_id=hid, **unseal(data, "password", f"config:{hid}"))
        default_host = raw.get("default_host") or next(iter(hosts.keys()), "")
        return HostsInventory(default_host=default_host, hosts=hosts)

    # 兼容回退：从 .env 读取单主机
    ssh_host = os.getenv("SSH_HOST", "").strip()
    fallback = HostConfig(
        host_id="default",
        hostname=ssh_host,
        port=int(os.getenv("SSH_PORT", "22")),
        user=os.getenv("SSH_USER", "root").strip(),
        key_path=os.getenv("SSH_KEY_PATH", "").strip(),
        password_env="SSH_PASSWORD",
        description="从 .env 加载的默认主机",
        allowed_log_dirs=[d.strip().rstrip("/") for d in os.getenv("SSH_LOG_DIRS", "/var/log").split(",") if d.strip()],
        allowed_services=[s.strip() for s in os.getenv("SSH_ALLOWED_SERVICES", "docker,nginx").split(",") if s.strip()],
        enabled=bool(ssh_host),
    )
    return HostsInventory(default_host="default", hosts={"default": fallback})


def save_inventory(inventory: HostsInventory) -> None:
    """将多主机清单持久化保存到 config/hosts.json（已加入 .gitignore）。"""
    serialized = {
        "default_host": inventory.default_host,
        "hosts": {
            hid: {
                "hostname": cfg.hostname,
                "port": cfg.port,
                "user": cfg.user,
                "key_path": cfg.key_path,
                "password_encrypted": seal(cfg.password, f"config:{hid}"),
                "password_env": cfg.password_env,
                "description": cfg.description,
                "allowed_log_dirs": cfg.allowed_log_dirs,
                "allowed_services": cfg.allowed_services,
                "blocked_command_patterns": cfg.blocked_command_patterns,
                "enabled": cfg.enabled,
            }
            for hid, cfg in inventory.hosts.items()
        },
    }
    write_config(HOSTS_CONFIG_PATH, serialized)
