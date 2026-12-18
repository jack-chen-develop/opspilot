"""
多主机运维 MCP Server（支持 stdio 和 streamable-http 模式）。
所有巡检与运维工具均支持可选参数 host（留空自动使用 hosts.json 中的 default_host）。
"""

import json
import os
import posixpath
import re
import shlex
import sys
from typing import Annotated, Literal

from pydantic import Field

from mcp.types import ToolAnnotations

try:
    from mcp.server.mcpserver import MCPServer
except ImportError:
    from mcp.server.fastmcp import FastMCP as MCPServer

from ops_agent import hardware
from ops_agent.approval import ApprovalGate, KEY_ENV
from ops_agent.audit import write_audit_log
from ops_agent.config import HostConfig, load_inventory
from ops_agent.memory import search_runbooks as _search_runbooks
from ops_agent.memory import upsert_runbook as _upsert_runbook
from ops_agent.ssh_pool import ssh_pool
from ops_agent.storage import query_metric_snapshots as _query_metric_snapshots

# 高危毁灭性命令黑名单（即使人工误点同意，底层也绝对禁止执行）
DANGEROUS_COMMAND_PATTERNS = [
    r"\brm\s+-[^\n]*r[^\n]*f[^\n]*\s+/(\s|$|\*)",  # rm -rf / 或 rm -rf /*
    r"\bmkfs(\.[a-z0-9]+)?\b",                      # 格式化磁盘
    r"\bdd\s+if=",                                  # 底层磁盘覆写
    r"\b(shutdown|reboot|poweroff|halt|init\s+[06])\b",
    r":\(\)\s*\{\s*:\s*\|\s*:\s*&\s*\}\s*;\s*:",   # Fork 炸弹
    r"\bchmod\s+-R\s+777\s+/(\s|$)",                # 破坏根目录权限
    r">\s*/dev/sd[a-z]",                            # 覆写块设备
]


def _validate_ssh_command(command: str) -> str | None:
    cmd = command.strip()
    if not cmd:
        return "错误：命令不能为空。"
    for pattern in DANGEROUS_COMMAND_PATTERNS:
        if re.search(pattern, cmd, flags=re.IGNORECASE):
            return f"安全拦截：检测到高危破坏性命令（匹配黑名单规则 `{pattern}`），系统已硬性禁止执行！"
    return None

mcp = MCPServer(
    name="multi-host-ops-mcp",
    instructions="多主机 Linux 运维巡检 MCP Server：支持主机发现、只读巡检、Docker 状态/日志排查以及受控服务重启。",
)


_gate = ApprovalGate(None)


def _approval_proof():
    try:
        meta = mcp.get_context().request_context.meta
    except (LookupError, ValueError):
        return None
    return getattr(meta, "opsApproval", None)


def _authorize(name, **args):
    allowed = _gate.consume(name, args, _approval_proof())
    write_audit_log("mcp-gate", name, args, True, allowed, 0, "", "authorization")
    if not allowed:
        raise PermissionError("此操作需要 OpsAgent 单次人工审批，请通过 OpsAgent 发起。")


def _resolve_host(host: str = "") -> tuple[HostConfig | None, str | None]:
    try:
        inventory = load_inventory()
        return inventory.get_host(host), None
    except ValueError as e:
        return None, str(e)


def _validate_service_name(host_cfg: HostConfig, service_name: str) -> str | None:
    if not re.fullmatch(r"[A-Za-z0-9._@-]+", service_name):
        return f"非法服务名 '{service_name}'：包含不允许的字符。"
    if service_name not in set(host_cfg.allowed_services):
        return (
            f"拒绝操作：服务 '{service_name}' 不在主机 '{host_cfg.host_id}' 的白名单中。"
            f"允许列表: {sorted(host_cfg.allowed_services)}"
        )
    return None


def _validate_log_path(host_cfg: HostConfig, log_path: str) -> str | None:
    if not log_path.startswith("/"):
        return "错误：log_path 必须是绝对路径（例如 /var/log/nginx/error.log）。"
    normalized = posixpath.normpath(log_path)
    if normalized != log_path and ".." in log_path:
        return "错误：不允许包含 '..' 路径穿越。"
    allowed_dirs = [d.rstrip("/") for d in host_cfg.allowed_log_dirs]
    if not any(normalized == d or normalized.startswith(d + "/") for d in allowed_dirs):
        return (
            f"拒绝访问：'{normalized}' 不在主机 '{host_cfg.host_id}' 的日志目录白名单中。"
            f"允许目录: {allowed_dirs}"
        )
    return None


def _validate_container_name(container_name: str) -> str | None:
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", container_name):
        return f"非法容器名 '{container_name}'：仅允许字母、数字及 _ . - 字符。"
    return None


# ============================================================================
# 1. 多主机发现工具
# ============================================================================

HostId = Annotated[str, Field(description="list_hosts 返回的主机 ID，留空使用默认主机。")]
Container = Annotated[str, Field(min_length=1, description="check_docker_status 返回的容器名称，如 web-01。")]
DatabaseContainer = Annotated[str, Field(description="数据库容器名称。留空先自动匹配运行中的容器，再尝试宿主机。")]
Service = Annotated[str, Field(min_length=1, description="目标主机允许列表中的 systemd 服务名，如 nginx。")]
LogFilter = Annotated[str, Field(description="忽略大小写的 grep 匹配表达式，如 timeout。留空不筛选。")]


@mcp.tool(annotations=ToolAnnotations(
    readOnlyHint=True, destructiveHint=False,
    idempotentHint=True, openWorldHint=False,
))
def list_hosts() -> str:
    """从本地清单返回默认主机及各主机的 ID、地址、端口和启用状态。选择远程目标前先调用，仅使用已启用的主机。"""
    inv = load_inventory()
    items = []
    for cfg in inv.hosts.values():
        items.append(
            {
                "host_id": cfg.host_id,
                "hostname": cfg.hostname,
                "port": cfg.port,
                "user": cfg.user,
                "description": cfg.description,
                "enabled": cfg.enabled,
                "is_default": cfg.host_id == inv.default_host,
            }
        )
    return json.dumps({"default_host": inv.default_host, "hosts": items}, ensure_ascii=False, indent=2)


# ============================================================================
# 2. 只读巡检工具
# ============================================================================

@mcp.tool(annotations=ToolAnnotations(
    readOnlyHint=True, destructiveHint=False,
    idempotentHint=True, openWorldHint=True,
))
def diagnose_hardware(host: HostId = "") -> str:
    """通过 SSH 只读检查 Linux CPU 温度、磁盘 SMART、NVIDIA GPU，并结合 CPU 和 I/O 负载诊断。返回 JSON 快照与建议，error 或 skipped 表示未完整采集，空建议不保证健康。"""
    cfg, err = _resolve_host(host)
    if err or cfg is None:
        return err or "未知主机错误"
    result = ssh_pool.exec_command(cfg, hardware.PROBE_COMMAND, timeout=20, output_limit=16000)
    return hardware.report(cfg.host_id, result)


@mcp.tool(annotations=ToolAnnotations(
    readOnlyHint=True, destructiveHint=False,
    idempotentHint=True, openWorldHint=True,
))
def check_system_health(host: HostId = "") -> str:
    """实时检查一台 Linux 主机，返回负载、内存、磁盘和 CPU 占用最高的五个进程。需要历史趋势时改用 query_metric_history。"""
    cfg, err = _resolve_host(host)
    if err or cfg is None:
        return err or "未知主机错误"

    cmd = (
        "echo '=== HOST & UPTIME ===' && hostname && uptime && "
        "echo '=== MEMORY ===' && free -h && "
        "echo '=== DISK ===' && df -h --total -x tmpfs -x devtmpfs 2>/dev/null || df -h && "
        "echo '=== TOP 5 CPU PROCESSES ===' && ps -eo pid,ppid,cmd,%mem,%cpu --sort=-%cpu | head -n 6"
    )
    res = ssh_pool.exec_command(cfg, cmd)
    if not res["ok"]:
        return json.dumps(res, ensure_ascii=False)
    return f"[host={cfg.host_id} ({cfg.hostname})]\n" + res["stdout"]


@mcp.tool(annotations=ToolAnnotations(
    readOnlyHint=True, destructiveHint=False,
    idempotentHint=True, openWorldHint=True,
))
def check_docker_status(host: HostId = "") -> str:
    """列出目标主机上全部 Docker 容器的名称、状态和端口，包括已停止的容器。可用返回的名称查询日志。"""
    cfg, err = _resolve_host(host)
    if err or cfg is None:
        return err or "未知主机错误"

    cmd = "if command -v docker >/dev/null 2>&1; then docker ps -a --format 'table {{.Names}}\t{{.Status}}\t{{.Ports}}'; else echo '该主机未安装 Docker'; fi"
    res = ssh_pool.exec_command(cfg, cmd)
    if not res["ok"]:
        return json.dumps(res, ensure_ascii=False)
    return f"[host={cfg.host_id}]\n" + (res["stdout"] or "当前没有任何 Docker 容器。")


@mcp.tool(annotations=ToolAnnotations(
    readOnlyHint=True, destructiveHint=False,
    idempotentHint=True, openWorldHint=True,
))
def check_docker_stats(host: HostId = "") -> str:
    """读取运行中 Docker 容器的单次资源快照，返回 CPU、内存和网络等统计。查看停止状态请用 check_docker_status。"""
    cfg, err = _resolve_host(host)
    if err or cfg is None:
        return err or "未知主机错误"

    cmd = (
        "if command -v docker >/dev/null 2>&1; then "
        "docker stats --no-stream --format 'table {{.Name}}\t{{.CPUPerc}}\t{{.MemUsage}}\t{{.MemPerc}}\t{{.NetIO}}\t{{.PIDs}}'; "
        "else echo '该主机未安装 Docker'; fi"
    )
    res = ssh_pool.exec_command(cfg, cmd, timeout=20)
    if not res["ok"]:
        return json.dumps(res, ensure_ascii=False)
    return f"[host={cfg.host_id}]\n" + (res["stdout"] or "当前没有运行中的 Docker 容器。")


@mcp.tool(annotations=ToolAnnotations(
    readOnlyHint=True, destructiveHint=False,
    idempotentHint=True, openWorldHint=True,
))
def read_docker_logs(
    container_name: Container,
    lines: Annotated[int, Field(ge=1, le=300, description="最多返回的日志行数。")] = 80,
    keyword: LogFilter = "",
    host: HostId = "",
) -> str:
    """返回指定容器最近的日志文本。提供关键词时仅在最近 500 行中筛选，返回最后若干条匹配记录。"""
    cfg, err = _resolve_host(host)
    if err or cfg is None:
        return err or "未知主机错误"

    c_err = _validate_container_name(container_name)
    if c_err:
        return c_err

    lines = max(1, min(lines, 300))
    safe_name = shlex.quote(container_name)
    if keyword.strip():
        safe_kw = shlex.quote(keyword.strip())
        cmd = f"docker logs --tail 500 --timestamps {safe_name} 2>&1 | grep -i -n -- {safe_kw} | tail -n {lines}"
    else:
        cmd = f"docker logs --tail {lines} --timestamps {safe_name} 2>&1"

    res = ssh_pool.exec_command(cfg, cmd, timeout=20)
    if "error" in res:
        return res["error"]
    return f"[host={cfg.host_id} container={container_name}]\n" + (
        res["stdout"] or res["stderr"] or "未匹配到日志内容。"
    )


@mcp.tool(annotations=ToolAnnotations(
    readOnlyHint=True, destructiveHint=False,
    idempotentHint=True, openWorldHint=True,
))
def list_processes(
    exclude_docker: Annotated[bool, Field(description="是否过滤容器进程。")] = True,
    sort_by: Annotated[Literal["cpu", "mem"], Field(description="按 CPU 或内存占用排序。")] = "cpu",
    limit: Annotated[int, Field(ge=1, le=100, description="最多返回的进程数。")] = 30,
    host: HostId = "",
) -> str:
    """按 CPU 或内存占用降序返回进程列表，包含进程 ID、用户和命令行。排查主机资源占用时使用。"""
    cfg, err = _resolve_host(host)
    if err or cfg is None:
        return err or "未知主机错误"

    limit = max(1, min(limit, 100))
    sort_flag = "-%mem" if sort_by.lower() == "mem" else "-%cpu"

    if exclude_docker:
        cmd = (
            f"echo 'PID USER %CPU %MEM ELAPSED COMMAND'; "
            f"ps -eo pid=,user=,%cpu=,%mem=,etime=,args= --sort={sort_flag} | "
            f"while read -r pid user cpu mem etime args; do "
            f"  case \"$args\" in '['*) continue ;; esac; "
            f"  if [ -r \"/proc/$pid/cgroup\" ] && grep -qE 'docker|containerd|kubepods' \"/proc/$pid/cgroup\" 2>/dev/null; then "
            f"    continue; "
            f"  fi; "
            f"  printf '%-7s %-10s %-5s %-5s %-12s %s\\n' \"$pid\" \"$user\" \"$cpu\" \"$mem\" \"$etime\" \"$args\"; "
            f"done | head -n {limit}"
        )
    else:
        cmd = f"ps -eo pid,user,%cpu,%mem,etime,args --sort={sort_flag} | head -n {limit + 1}"

    res = ssh_pool.exec_command(cfg, cmd)
    if not res["ok"]:
        return json.dumps(res, ensure_ascii=False)
    return f"[host={cfg.host_id}]\n" + (res["stdout"] or "未查询到符合条件的进程。")


@mcp.tool(annotations=ToolAnnotations(
    readOnlyHint=True, destructiveHint=False,
    idempotentHint=True, openWorldHint=True,
))
def check_listening_ports(host: HostId = "") -> str:
    """列出目标主机正在监听的 TCP 和 UDP 端口及可见的进程信息，用于核对服务是否已监听。仅查询本机套接字。"""
    cfg, err = _resolve_host(host)
    if err or cfg is None:
        return err or "未知主机错误"

    res = ssh_pool.exec_command(cfg, "ss -tulnp 2>/dev/null || netstat -tulnp 2>/dev/null")
    if not res["ok"]:
        return json.dumps(res, ensure_ascii=False)
    return f"[host={cfg.host_id}]\n" + (res["stdout"] or "未获取到监听端口信息。")


@mcp.tool(annotations=ToolAnnotations(
    readOnlyHint=True, destructiveHint=False,
    idempotentHint=True, openWorldHint=True,
))
def check_service_status(service_name: Service, host: HostId = "") -> str:
    """只读查询允许列表内的 systemd 服务，返回活动状态、服务详情及近期日志，适合重启前确认故障。"""
    cfg, err = _resolve_host(host)
    if err or cfg is None:
        return err or "未知主机错误"

    s_err = _validate_service_name(cfg, service_name)
    if s_err:
        return s_err

    safe_name = shlex.quote(service_name)
    res = ssh_pool.exec_command(cfg, f"systemctl is-active {safe_name}; systemctl status {safe_name} --no-pager -n 10")
    if "error" in res:
        return res["error"]
    return f"[host={cfg.host_id}]\n" + (res["stdout"] or res["stderr"] or f"未获取到服务 {service_name} 状态。")


@mcp.tool(annotations=ToolAnnotations(
    readOnlyHint=True, destructiveHint=False,
    idempotentHint=True, openWorldHint=True,
))
def read_remote_log(
    log_path: Annotated[str, Field(min_length=1, description="允许目录下的绝对文件路径，如 /var/log/syslog。")],
    lines: Annotated[int, Field(ge=1, le=200, description="最多返回的日志行数。")] = 50,
    keyword: LogFilter = "",
    host: HostId = "",
) -> str:
    """读取允许目录内的远程日志文件末尾，返回文本或拒绝原因。指定关键词时返回文件中最后若干条匹配记录。"""
    cfg, err = _resolve_host(host)
    if err or cfg is None:
        return err or "未知主机错误"

    p_err = _validate_log_path(cfg, log_path)
    if p_err:
        return p_err

    lines = max(1, min(lines, 200))
    safe_path = shlex.quote(log_path)
    if keyword.strip():
        safe_kw = shlex.quote(keyword.strip())
        cmd = f"grep -i -n -- {safe_kw} {safe_path} | tail -n {lines}"
    else:
        cmd = f"tail -n {lines} -- {safe_path}"

    res = ssh_pool.exec_command(cfg, cmd)
    if "error" in res:
        return res["error"]
    return f"[host={cfg.host_id}]\n" + (res["stdout"] or res["stderr"] or f"日志 {log_path} 未匹配到内容。")


# ============================================================================
# 3. 敏感变更工具（必须经由 Agent 人工审批拦截）
# ============================================================================

@mcp.tool(annotations=ToolAnnotations(
    readOnlyHint=False, destructiveHint=True,
    idempotentHint=False, openWorldHint=True,
))
def restart_service(service_name: Service, host: HostId = "") -> str:
    """[敏感操作] 通过 OpsAgent 审批后重启指定 systemd 服务并返回活动状态。可能中断连接，独立服务拒绝执行，请勿自动重试。"""
    _authorize("restart_service", host=host, service_name=service_name)
    cfg, err = _resolve_host(host)
    if err or cfg is None:
        return err or "未知主机错误"

    s_err = _validate_service_name(cfg, service_name)
    if s_err:
        return s_err

    safe_name = shlex.quote(service_name)
    res = ssh_pool.exec_command(cfg, f"systemctl restart {safe_name} && systemctl is-active {safe_name}", timeout=30)
    if not res["ok"]:
        return f"[{cfg.host_id}] 重启服务 {service_name} 失败：{res.get('error') or res.get('stderr')}"
    return f"[{cfg.host_id}] 服务 {service_name} 重启成功，当前状态：{res['stdout']}"


@mcp.tool(annotations=ToolAnnotations(
    readOnlyHint=False, destructiveHint=True,
    idempotentHint=False, openWorldHint=True,
))
def restart_docker_container(container_name: Container, host: HostId = "") -> str:
    """[敏感操作] 通过 OpsAgent 审批后重启指定 Docker 容器，短暂等待后返回运行状态。可能中断请求，独立服务拒绝执行。"""
    _authorize("restart_docker_container", host=host, container_name=container_name)
    cfg, err = _resolve_host(host)
    if err or cfg is None:
        return err or "未知主机错误"

    c_err = _validate_container_name(container_name)
    if c_err:
        return c_err

    safe_name = shlex.quote(container_name)
    cmd = (
        f"docker restart {safe_name} && sleep 2 && "
        f"docker ps --filter name=^/{safe_name}$ --format 'table {{{{.Names}}}}\t{{{{.Status}}}}'"
    )
    res = ssh_pool.exec_command(cfg, cmd, timeout=30)
    if not res["ok"]:
        return f"[{cfg.host_id}] 重启容器 {container_name} 失败：{res.get('error') or res.get('stderr')}"
    return f"[{cfg.host_id}] 容器 {container_name} 重启并复查完成：\n{res['stdout']}"


@mcp.tool(annotations=ToolAnnotations(
    readOnlyHint=False, destructiveHint=True,
    idempotentHint=False, openWorldHint=True,
))
def run_ssh_command(
    command: Annotated[str, Field(min_length=1, description="待审批的 Linux 命令，不要包含明文凭据。")],
    reason: Annotated[str, Field(min_length=1, description="说明执行目的及预期影响，供审批人判断。")],
    host: HostId = "",
) -> str:
    """[敏感操作] 仅在专用工具无法满足需求时，通过 OpsAgent 审批执行一条远程命令。返回退出码和输出或错误。独立服务拒绝执行。"""
    _authorize("run_ssh_command", host=host, command=command, reason=reason)
    cfg, err = _resolve_host(host)
    if err or cfg is None:
        return err or "未知主机错误"

    if not reason.strip():
        return "错误：请填写执行命令的原因。"
    c_err = _validate_ssh_command(command)
    if c_err:
        return c_err

    res = ssh_pool.exec_command(cfg, command, timeout=25)
    if "error" in res:
        return res["error"]
    output = res["stdout"] or res["stderr"] or "(命令执行完成，无输出)"
    return f"[host={cfg.host_id} exit_code={res['exit_code']}]\n{output}"


# ============================================================================
# 4. 运维记忆自进化工具（Runbook 经验库）
# ============================================================================

@mcp.tool(annotations=ToolAnnotations(
    readOnlyHint=True, destructiveHint=False,
    idempotentHint=True, openWorldHint=False,
))
def search_runbooks(query: Annotated[str, Field(description="空格分隔的检索词，留空返回最近记录。")] = "") -> str:
    """在本地运维经验库按关键词检索，返回最多五条匹配记录或无匹配提示。排查重复故障前可先检索。"""
    entries = _search_runbooks(query=query, limit=5)
    if not entries:
        return "运维经验库中暂无匹配记录。"
    return json.dumps([e.model_dump() for e in entries], ensure_ascii=False, indent=2)


@mcp.tool(annotations=ToolAnnotations(
    readOnlyHint=False, destructiveHint=True,
    idempotentHint=False, openWorldHint=False,
))
def save_runbook(
    title: Annotated[str, Field(min_length=1, description="唯一标题，同名会覆盖。")],
    symptoms: Annotated[str, Field(min_length=1, description="可观察到的故障现象。")],
    root_cause: Annotated[str, Field(min_length=1, description="已确认的故障原因。")],
    solution: Annotated[str, Field(min_length=1, description="可复用的解决步骤和验证方法。")],
    host: Annotated[str, Field(description="适用主机 ID，all 表示通用方案。")] = "all",
) -> str:
    """将已确认的故障处理方案写入本地经验库，返回记录 ID 和标题。同名标题忽略大小写并覆盖旧记录，内容不要包含凭据。"""
    entry = _upsert_runbook(
        title=title,
        symptoms=symptoms,
        root_cause=root_cause,
        solution=solution,
        host=host,
    )
    return f"已沉淀运维经验 [{entry.id}] {entry.title}（后续遇到类似问题将自动检索复用）。"


# ============================================================================
# 5. 巡检历史趋势 & 数据库只读诊断工具（MySQL / Redis）
# ============================================================================

@mcp.tool(annotations=ToolAnnotations(
    readOnlyHint=True, destructiveHint=False,
    idempotentHint=True, openWorldHint=False,
))
def query_metric_history(
    host: Annotated[str, Field(description="主机 ID，留空查询全部主机。")] = "",
    days: Annotated[int, Field(ge=1, le=90, description="从现在向前查询的天数。")] = 7,
) -> str:
    """按时间倒序返回本地保存的最多 30 条巡检快照，包括负载、内存和磁盘指标。不会发起实时巡检。"""
    rows = _query_metric_snapshots(host_id=host, days=days, limit=30)
    if not rows:
        return "暂无历史指标快照记录（可先在主机资产面板探活或执行巡检）。"
    return json.dumps(rows, ensure_ascii=False, indent=2)


@mcp.tool(annotations=ToolAnnotations(
    readOnlyHint=True, destructiveHint=False,
    idempotentHint=True, openWorldHint=True,
))
def diagnose_mysql(container_name: DatabaseContainer = "", host: HostId = "") -> str:
    """只读查询 MySQL 的连接、活动查询和慢查询统计，返回诊断文本或错误。适合排查连接耗尽和查询积压。"""
    cfg, err = _resolve_host(host)
    if err or cfg is None:
        return err or "未知主机错误"

    if container_name.strip():
        c_err = _validate_container_name(container_name.strip())
        if c_err:
            return c_err
        safe_c = shlex.quote(container_name.strip())
        target_cmd = f"C={safe_c}"
    else:
        target_cmd = "C=$(docker ps --format '{{.Names}}' 2>/dev/null | grep -i mysql | head -n 1)"

    # 严格只读 SQL：优先使用容器内 mysqladmin / mysql，若需要密码则友好提示
    cmd = (
        f"{target_cmd}; "
        "if [ -n \"$C\" ]; then "
        "  echo \"=== MYSQL CONTAINER: $C ===\"; "
        "  docker stats --no-stream --format 'CPU={{.CPUPerc}} MEM={{.MemUsage}} ({{.MemPerc}})' \"$C\" 2>/dev/null; "
        "  docker exec \"$C\" sh -c 'mysql -u root ${MYSQL_ROOT_PASSWORD:+-p\"$MYSQL_ROOT_PASSWORD\"} -e \""
        "SHOW GLOBAL STATUS WHERE Variable_name IN (\\\"Threads_connected\\\",\\\"Threads_running\\\",\\\"Slow_queries\\\",\\\"Aborted_connects\\\",\\\"Uptime\\\"); "
        "SHOW VARIABLES WHERE Variable_name = \\\"max_connections\\\"; "
        "SHOW PROCESSLIST;\" 2>&1' || true; "
        "elif command -v mysql >/dev/null 2>&1; then "
        "  echo '=== HOST MYSQL ==='; "
        "  mysql -e 'SHOW GLOBAL STATUS WHERE Variable_name IN (\"Threads_connected\",\"Slow_queries\",\"Uptime\"); SHOW PROCESSLIST;' 2>&1 || true; "
        "else echo '未检测到运行中的 MySQL 容器或本地 MySQL 客户端'; fi"
    )
    res = ssh_pool.exec_command(cfg, cmd, timeout=20)
    if "error" in res:
        return res["error"]
    return f"[host={cfg.host_id}]\n" + (res["stdout"] or res["stderr"] or "未获取到 MySQL 诊断输出。")


@mcp.tool(annotations=ToolAnnotations(
    readOnlyHint=True, destructiveHint=False,
    idempotentHint=True, openWorldHint=True,
))
def diagnose_redis(container_name: DatabaseContainer = "", host: HostId = "") -> str:
    """只读查询 Redis 的内存、碎片率、连接数、缓存命中计数和键空间统计，返回诊断文本或错误。"""
    cfg, err = _resolve_host(host)
    if err or cfg is None:
        return err or "未知主机错误"

    if container_name.strip():
        c_err = _validate_container_name(container_name.strip())
        if c_err:
            return c_err
        safe_c = shlex.quote(container_name.strip())
        target_cmd = f"C={safe_c}"
    else:
        target_cmd = "C=$(docker ps --format '{{.Names}}' 2>/dev/null | grep -i redis | head -n 1)"

    cmd = (
        f"{target_cmd}; "
        "if [ -n \"$C\" ]; then "
        "  echo \"=== REDIS CONTAINER: $C ===\"; "
        "  docker exec \"$C\" sh -c 'redis-cli ${REDIS_PASSWORD:+-a \"$REDIS_PASSWORD\"} INFO memory stats clients keyspace 2>&1 | grep -E \"^(#|used_memory_human|maxmemory_human|mem_fragmentation_ratio|connected_clients|keyspace_hits|keyspace_misses|evicted_keys|db[0-9]+)\"' || true; "
        "elif command -v redis-cli >/dev/null 2>&1; then "
        "  echo '=== HOST REDIS ==='; "
        "  redis-cli INFO memory stats clients keyspace 2>&1 | grep -E '^(#|used_memory_human|maxmemory_human|mem_fragmentation_ratio|connected_clients|keyspace_hits|keyspace_misses|evicted_keys|db[0-9]+)' || true; "
        "else echo '未检测到运行中的 Redis 容器或本地 redis-cli'; fi"
    )
    res = ssh_pool.exec_command(cfg, cmd, timeout=20)
    if "error" in res:
        return res["error"]
    return f"[host={cfg.host_id}]\n" + (res["stdout"] or res["stderr"] or "未获取到 Redis 诊断输出。")


# ============================================================================
# 4. 巡检 Prompt 模板
# ============================================================================

@mcp.prompt()
def daily_inspection(host: str = "") -> str:
    """生成针对指定主机（或默认主机）的标准日常巡检指令。"""
    target = f"主机 `{host}`" if host else "默认主机"
    return (
        f"请对 {target} 执行一次完整的日常巡检：\n"
        f"1. 调用 check_system_health 并调用 diagnose_hardware 联合检查硬件、宿主机负载、内存、磁盘（关注超过 80% 的指标）；\n"
        f"2. 调用 check_docker_status 和 check_docker_stats 检查所有容器状态及 CPU/内存占用；\n"
        f"3. 如发现有异常退出或资源异常的容器，调用 read_docker_logs 查看其最近报错日志；\n"
        f"4. 最后输出清晰的结构化巡检结论（总体状态 🟢/🟡/🔴、关键指标、风险项与建议）。"
    )


def run_server(http_mode: bool = False) -> None:
    global _gate
    key = os.environ.pop(KEY_ENV, None)
    _gate = ApprovalGate(None if http_mode else key)
    if http_mode:
        print("以 Streamable HTTP 模式启动多主机运维 MCP Server...", file=sys.stderr)
        mcp.run(transport="streamable-http")
    else:
        mcp.run(transport="stdio")


if __name__ == "__main__":
    run_server(http_mode="--http" in sys.argv)
