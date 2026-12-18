"""
多主机 SSH 长连接池：按 host_id 复用 SSH 会话，支持 keepalive、线程安全锁与断线自动重连。
"""

import atexit
import logging
import os
import threading
import time

import paramiko

from ops_agent.config import HostConfig
from ops_agent.redactor import redact_secrets

logging.getLogger("paramiko").setLevel(logging.WARNING)

# 单次工具返回最大字符数（保留首尾关键内容，中间折叠，既保信息又省 Token）
MAX_OUTPUT_CHARS = 3000


def verified_ssh_client() -> paramiko.SSHClient:
    """Use OpenSSH trust records for all transports, including nonstandard ports."""
    client = paramiko.SSHClient()
    client.load_system_host_keys()
    extra = os.getenv("OPSPILOT_KNOWN_HOSTS", "").strip()
    if extra:
        client.load_system_host_keys(os.path.expanduser(extra))
    client.set_missing_host_key_policy(paramiko.RejectPolicy())
    return client


def _compact_output(text: str, max_chars: int = MAX_OUTPUT_CHARS) -> str:
    if len(text) <= max_chars:
        return text
    head = max_chars // 2
    tail = max_chars - head
    omitted = len(text) - max_chars
    return f"{text[:head]}\n\n... [中间省略 {omitted} 字符以节省 Token] ...\n\n{text[-tail:]}"


def _collect(channel, timeout):
    deadline = time.monotonic() + timeout
    out, err = bytearray(), bytearray()
    try:
        while time.monotonic() < deadline:
            if channel.recv_ready():
                out.extend(channel.recv(32768))
            if channel.recv_stderr_ready():
                err.extend(channel.recv_stderr(32768))
            if len(out) + len(err) > 8 * 1024 * 1024:
                raise OverflowError
            if channel.recv_ready() or channel.recv_stderr_ready():
                continue
            if channel.exit_status_ready() and (channel.eof_received or channel.closed):
                if channel.recv_ready() or channel.recv_stderr_ready():
                    continue
                status = channel.recv_exit_status()
                if status == -1:
                    raise EOFError
                return status, out, err
            time.sleep(0.01)
        raise TimeoutError
    finally:
        channel.close()


class SSHConnectionPool:
    def __init__(self) -> None:
        self._clients: dict[str, paramiko.SSHClient] = {}
        self._locks: dict[str, threading.Lock] = {}
        self._global_lock = threading.Lock()

    def _get_lock(self, host_id: str) -> threading.Lock:
        with self._global_lock:
            if host_id not in self._locks:
                self._locks[host_id] = threading.Lock()
            return self._locks[host_id]

    def _is_alive(self, host_id: str) -> bool:
        client = self._clients.get(host_id)
        if client is None:
            return False
        transport = client.get_transport()
        return transport is not None and transport.is_active()

    def _connect(self, host: HostConfig) -> paramiko.SSHClient:
        self.close_host(host.host_id)
        ssh = verified_ssh_client()

        kwargs: dict = {
            "hostname": host.hostname,
            "port": host.port,
            "username": host.user,
            "timeout": 8,
        }
        password = host.resolve_password()
        if host.key_path:
            kwargs["key_filename"] = os.path.expanduser(host.key_path)
        elif password:
            kwargs["password"] = password
        else:
            kwargs["look_for_keys"] = True

        ssh.connect(**kwargs)
        transport = ssh.get_transport()
        if transport is not None:
            transport.set_keepalive(30)
        self._clients[host.host_id] = ssh
        return ssh

    def exec_command(self, host: HostConfig, command: str, timeout: int = 15, *, output_limit: int = MAX_OUTPUT_CHARS) -> dict:
        if not host.hostname:
            return {"ok": False, "error": f"主机 '{host.host_id}' 未配置 hostname。"}

        lock = self._get_lock(host.host_id)
        with lock:
            submitted = False
            for attempt in range(2):
                try:
                    ssh = self._clients[host.host_id] if self._is_alive(host.host_id) else self._connect(host)
                    submitted = True
                    _, stdout, stderr = ssh.exec_command(command, timeout=timeout)
                    exit_code, stdout, stderr = _collect(stdout.channel, timeout)
                    out = _compact_output(redact_secrets(stdout.decode("utf-8", errors="replace").strip()), output_limit)
                    err = _compact_output(redact_secrets(stderr.decode("utf-8", errors="replace").strip()), 1500)
                    return {
                        "ok": exit_code == 0,
                        "exit_code": exit_code,
                        "stdout": out,
                        "stderr": err,
                    }
                except Exception:
                    self.close_host(host.host_id)
                    if submitted:
                        return {"ok": False, "error": "SSH command outcome unknown (connection, timeout or 8 MiB limit). Verify state before retrying."}
                    if attempt == 1:
                        return {"ok": False, "error": "SSH 连接或执行失败，请检查主机密钥、认证信息和网络。"}

    def install_once(self, host: HostConfig, command: str) -> dict:
        """Use only the already checked connection. Never retry an uncertain write."""
        with self._get_lock(host.host_id):
            if not self._is_alive(host.host_id):
                return {"ok": False}
            try:
                client = self._clients[host.host_id]
                _, stdout, _ = client.exec_command(
                    "export PATH=/usr/sbin:/usr/bin:/sbin:/bin; " + command +
                    " </dev/null >/dev/null 2>&1", timeout=15)
                channel = stdout.channel
                deadline = time.monotonic() + 180
                while not channel.exit_status_ready():
                    if time.monotonic() >= deadline:
                        channel.close()
                        return {"ok": False}
                    time.sleep(0.2)
                code = channel.recv_exit_status()
                return {"ok": code == 0, "exit_code": code}
            except Exception:
                self.close_host(host.host_id)
                return {"ok": False}

    def close_host(self, host_id: str) -> None:
        client = self._clients.pop(host_id, None)
        if client is not None:
            try:
                client.close()
            except Exception:
                pass

    def close_all(self) -> None:
        for hid in list(self._clients.keys()):
            self.close_host(hid)


ssh_pool = SSHConnectionPool()
atexit.register(ssh_pool.close_all)
