"""One-use web approvals for installing fixed diagnostic packages."""
import json
import secrets
import threading
import time
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, StrictBool

from ops_agent import hardware
from ops_agent.audit import write_audit_log
from ops_agent.config import load_inventory
from ops_agent.ssh_pool import SSHConnectionPool

router = APIRouter()
_pending = {}
_busy = set()
_lock = threading.Lock()

CHECK = """export PATH=/usr/sbin:/usr/bin:/sbin:/bin
echo probe
for c in apt-get dnf yum smartctl timeout awk nvidia-smi sudo; do
    command -v "$c" >/dev/null && echo "$c"
done
if [ "$(id -u)" = 0 ]; then echo root; fi
echo done"""

MANAGERS = {
    "apt-get": "env DEBIAN_FRONTEND=noninteractive apt-get -y --no-install-recommends --no-remove install",
    "dnf": "dnf -y install",
    "yum": "yum -y install",
}
PACKAGES = {"smartctl": "smartmontools", "timeout": "coreutils", "awk": "gawk"}


class Decision(BaseModel):
    token: str
    approved: StrictBool


def local_request(request):
    origin = urlsplit(request.headers.get("origin", ""))
    if (not request.client or request.client.host not in ("127.0.0.1", "::1")
            or origin.hostname not in ("localhost", "127.0.0.1", "::1")
            or origin.scheme not in ("http", "https")
            or origin.netloc != request.headers.get("host")):
        raise HTTPException(403, "请在本机通过 localhost 或 127.0.0.1 打开控制台。")


def target(host_id):
    try:
        return load_inventory().get_host(host_id)
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc


def inspect(pool, cfg):
    result = pool.exec_command(cfg, CHECK)
    lines = result.get("stdout", "").splitlines()
    if not result["ok"] or lines[:1] != ["probe"] or lines[-1:] != ["done"]:
        raise HTTPException(502, "SSH 环境检查失败，请检查连接与主机密钥。")
    found = set(lines)
    manager = next((m for m in MANAGERS if m in found), None)
    packages = [pkg for cmd, pkg in PACKAGES.items() if cmd not in found]
    command = None
    reason = None
    if packages:
        if not manager:
            reason = "仅支持 apt-get、dnf 或 yum。"
        elif not {"root", "sudo"} & found:
            reason = "当前账号不是 root 且无 sudo，已保留基础检测。"
        else:
            prefix = "" if "root" in found else "sudo -n "
            command = prefix + MANAGERS[manager] + " " + " ".join(packages)
    return dict(host=cfg.host_id, hostname=cfg.hostname, port=cfg.port, user=cfg.user,
                manager=manager, packages=packages, command=command, reason=reason,
                nvidia="nvidia-smi" in found)


def diagnose(pool, cfg):
    result = pool.exec_command(cfg, hardware.PROBE_COMMAND, timeout=20, output_limit=16000)
    return json.loads(hardware.report(cfg.host_id, result))


@router.post("/api/hosts/{host_id}/hardware")
def hardware_snapshot(host_id: str):
    """Read metrics only. No package checks, privilege escalation or installation."""
    cfg = target(host_id)
    pool = SSHConnectionPool()
    try:
        return diagnose(pool, cfg)
    finally:
        pool.close_all()


@router.post("/api/hosts/{host_id}/deep/plan")
def plan(host_id: str, request: Request):
    local_request(request)
    cfg = target(host_id)
    pool = SSHConnectionPool()
    try:
        info = inspect(pool, cfg)
        if not info["command"]:
            return {**info, "report": diagnose(pool, cfg)}
        token = secrets.token_urlsafe(32)
        with _lock:
            now = time.monotonic()
            for key, (expiry, _) in list(_pending.items()):
                if expiry <= now:
                    del _pending[key]
            _pending[token] = (now + 180, info)
        return {**info, "token": token}
    finally:
        pool.close_all()


@router.post("/api/hosts/{host_id}/deep/decision")
def decide(host_id: str, body: Decision, request: Request):
    local_request(request)
    with _lock:
        expiry, info = _pending.pop(body.token, (0, None))
        if not info or expiry <= time.monotonic() or info["host"] != host_id:
            raise HTTPException(409, "确认已过期或无效，请重新检查。")
        if host_id in _busy:
            raise HTTPException(409, "该主机正在安装，请稍后重新检查。")
        _busy.add(host_id)
    pool = SSHConnectionPool()
    start = time.monotonic()

    def audit(event):
        write_audit_log("web", "enable_deep_diagnostics", {"host": host_id},
                        True, body.approved, int((time.monotonic()-start)*1000), "", event=event)

    try:
        if not body.approved:
            audit("approval_denied")
            return {"cancelled": True}
        cfg = target(host_id)
        if inspect(pool, cfg) != info:
            raise HTTPException(409, "主机或组件清单已改变，请重新确认。")
        audit("install_started")
        # Never replay a package transaction on a lost SSH connection.
        result = pool.install_once(cfg, info["command"])
        report = diagnose(pool, cfg)
        try:
            remaining = inspect(pool, cfg)["packages"]
        except HTTPException:
            remaining = None
        ok = result["ok"] and remaining == []
        audit("install_verified" if ok else "install_unverified")
        return {**info, "installed": ok, "remaining": remaining,
                "exit_code": result.get("exit_code"), "report": report}
    finally:
        pool.close_all()
        with _lock:
            _busy.discard(host_id)
