"""
危险命令校验模块：可独立测试的纯函数黑名单 + 词法分析规则。

纵深防御说明
===========
本黑名单只是安全体系的最后一道兜底，而不是主要防线。OpsPilot 的核心防线
始终是 Human-in-the-loop 人工审批：所有敏感工具调用都必须由运维人员逐次
确认，一次性审批凭据（nonce）用后即焚。黑名单存在的意义是拦住"审批人
误点同意"或"模型构造出毁灭性命令"这类极端情况。任何黑名单都必然存在
被绕过的可能，因此它不能也不应替代人工审批这道核心防线。

校验流程（validate_command）：
1. 正则黑名单层：保留原有毁灭性模式，并覆盖嵌套引号 / $(...) / 反引号等
   词法分析覆盖不到的场景；
2. 词法分析层：按引号感知的方式把命令切分为 | ; && 管道片段，逐片段用
   shlex 分词后做语义级检查（rm 参数解析、find 起点、管道执行 shell、
   重定向目标、电源命令位置等），避免对 grep 参数中的关键词误报；
3. extra_blocked_patterns：主机级附加规则（config/hosts.json 可选字段
   blocked_command_patterns），与内置规则叠加生效。
"""

import re
import shlex
from collections.abc import Sequence

# ---------------------------------------------------------------------------
# 第一层：正则黑名单（对整条命令文本匹配，含引号/命令替换内的内容）
# ---------------------------------------------------------------------------
DANGEROUS_COMMAND_PATTERNS = [
    r"\brm\s+-[^\n]*r[^\n]*f[^\n]*\s+/(\s|$|\*)",   # rm 递归+强制删 /（含 sh -c 'rm -rf /' 等嵌套形态）
    r"\bmkfs(\.[a-z0-9]+)?\b",                        # 格式化磁盘
    r"\bdd\b[^|;&]*\bof\s*=\s*/dev/",                 # dd 写入块设备
    r":\(\)\s*\{\s*:\s*\|\s*:\s*&\s*\}\s*;\s*:",      # Fork 炸弹
    r"\bchmod\s+-[^\n]*R[^\n]*\s*777\s+/(\s|$|\*)",   # 递归破坏根目录权限
]

# ---------------------------------------------------------------------------
# 第二层：词法分析用的模式与集合
# ---------------------------------------------------------------------------
# 真实的块设备路径（排除 /dev/null、/dev/zero、/dev/std* 等字符设备）
_BLOCK_DEVICE = re.compile(
    r"^/dev/(?:sd[a-z]+|nvme\d+|vd[a-z]+|xvd[a-z]+|hd[a-z]+|mmcblk\d+|loop\d+)"
)
_REDIRECT_TOKEN = re.compile(r"^\d*>{1,2}$")
_REDIRECT_ATTACHED = re.compile(r"^\d*>{1,2}/dev/(?:sd|nvme|vd|xvd|hd|mmcblk|loop)")
_NUMERIC_MODE = re.compile(r"^[0-7]{3,4}$")

# 可以作为管道执行目标或交互前缀的 shell
_SHELLS = {"sh", "bash", "dash", "zsh", "ksh", "ash", "csh", "tcsh"}
# 电源/重启类命令：仅在"命令位"出现时拦截（grep/journalctl 的参数不算）
_POWER_COMMANDS = {"shutdown", "reboot", "poweroff", "halt"}
# 作用在 /dev/* 上即可判定为毁灭性的工具
_DEVICE_TOOLS = {"shred", "wipefs", "truncate"}


def _deny(reason: str) -> str:
    return f"安全拦截：检测到高危破坏性命令（{reason}），系统已硬性禁止执行！"


def _matches(pattern: str, cmd: str) -> bool:
    try:
        return re.search(pattern, cmd, flags=re.IGNORECASE) is not None
    except re.error:
        # 主机级自定义规则写了非法正则时退化为子串匹配，宁可保守
        return pattern.lower() in cmd.lower()


def _segments(cmd: str) -> list[list[str]]:
    """按 | ; && || 换行 切分命令片段（感知引号），再对每段 shlex 分词。"""
    parts: list[str] = []
    buf: list[str] = []
    quoted = None
    for ch in cmd:
        if quoted:
            buf.append(ch)
            if ch == quoted:
                quoted = None
        elif ch in ("'", '"'):
            quoted = ch
            buf.append(ch)
        elif ch in "|;&\n":
            if buf:
                parts.append("".join(buf))
                buf = []
        else:
            buf.append(ch)
    if buf:
        parts.append("".join(buf))
    return [_tokenize(part) for part in parts]


def _tokenize(segment: str) -> list[str]:
    try:
        return shlex.split(segment)
    except ValueError:
        # 引号不配对等场景退化为空白切分，宁可保守
        return segment.split()


def _is_root_target(token: str) -> bool:
    """目标是根目录或家目录本身（/ 、//、/*、~、$HOME 等）。"""
    if token and not token.strip("/"):  # "/"、"//"、"///" 都指向根目录
        return True
    return token in {"/*", "~", "~/", "~/*", "$HOME", "${HOME}"}


def _rm_violation(args: list[str]) -> str | None:
    """解析 rm 的参数 token：同时具备递归与强制、且目标为根/家目录时拦截。

    注意不要误拦 `rm -rf /tmp/foo` 这类正常清理命令。
    """
    recursive = force = False
    targets: list[str] = []
    for token in args:
        if token == "--":
            continue
        if token.startswith("--"):
            if token == "--recursive":
                recursive = True
            elif token == "--force":
                force = True
        elif token.startswith("-") and len(token) > 1:
            cluster = token[1:]
            if "r" in cluster or "R" in cluster:
                recursive = True
            if "f" in cluster:
                force = True
        else:
            targets.append(token)
    if recursive and force and any(_is_root_target(t) for t in targets):
        return "rm 递归 + 强制删除根目录或家目录"
    return None


def _chmod_violation(args: list[str]) -> str | None:
    recursive = any(t.startswith("-") and "R" in t for t in args)
    has_777 = "777" in args
    targets = [t for t in args if not t.startswith("-")]
    if recursive and has_777 and any(_is_root_target(t) for t in targets):
        return "chmod 递归 777 根目录"
    return None


def _find_violation(args: list[str]) -> str | None:
    """拦截起点为 / 的 find ... -delete / find ... -exec rm ... 形态。"""
    destructive = "-delete" in args
    if not destructive and "-exec" in args:
        after = args[args.index("-exec") + 1:]
        destructive = any(
            a.rsplit("/", 1)[-1].strip("{};+ \t") == "rm" for a in after[:2]
        )
    if not destructive:
        return None
    start = None
    for token in args:
        if token in {"-H", "-L", "-P"}:
            continue
        if token.startswith("-"):
            break
        start = token
        break
    if start is not None and _is_root_target(start):
        return "find 从根目录出发的批量删除"
    return None


def _device_tool_violation(head: str, args: list[str]) -> str | None:
    """shred / wipefs / truncate 作用于 /dev/* 时拦截。"""
    if head in _DEVICE_TOOLS and any(a.startswith("/dev/") for a in args):
        return f"{head} 作用于设备 /dev/*"
    return None


def _redirect_violation(tokens: list[str]) -> str | None:
    """直接重定向写块设备：> /dev/sd*、2> /dev/nvme* 等。"""
    for index, token in enumerate(tokens):
        if _REDIRECT_TOKEN.fullmatch(token):
            if index + 1 < len(tokens) and _BLOCK_DEVICE.match(tokens[index + 1]):
                return f"重定向覆写块设备 {tokens[index + 1]}"
        elif _REDIRECT_ATTACHED.match(token):
            return f"重定向覆写块设备 {token}"
    return None


def _segment_violation(head: str, tokens: list[str], is_pipe_target: bool) -> str | None:
    args = tokens[1:]
    if is_pipe_target and head in _SHELLS:
        return f"管道执行任意脚本（... | {head}）"
    if head in _POWER_COMMANDS:
        return f"电源/重启命令 {head}"
    if head == "init" and args and args[0] in {"0", "6"}:
        return "init 切换运行级别（关机/重启）"
    if head == "systemctl":
        for arg in args:
            if arg.startswith("-"):
                continue
            if arg in {"reboot", "poweroff", "halt"}:
                return f"systemctl {arg}"
            break
    if head == "rm":
        return _rm_violation(args)
    if head == "chmod":
        return _chmod_violation(args)
    if head == "find":
        return _find_violation(args)
    if head in _DEVICE_TOOLS:
        return _device_tool_violation(head, args)
    if head == "tee":
        if any(_BLOCK_DEVICE.match(a) for a in args):
            return "tee 覆写块设备"
    return _redirect_violation(tokens)


def _inspect_tokens(cmd: str) -> str | None:
    segments = _segments(cmd)
    for index, tokens in enumerate(segments):
        if not tokens:
            continue
        # 剥掉 sudo 前缀，识别真正的命令；支持 /sbin/reboot 之类绝对路径
        while tokens and tokens[0] == "sudo":
            tokens = tokens[1:]
        if not tokens:
            continue
        head = tokens[0].rsplit("/", 1)[-1]
        reason = _segment_violation(head, tokens, is_pipe_target=index > 0)
        if reason:
            return reason
    return None


def validate_command(command: str, extra_blocked_patterns: Sequence[str] = ()) -> str | None:
    """
    校验一条远程 shell 命令；命中危险规则时返回拒绝原因文案，放行返回 None。

    extra_blocked_patterns 为主机级附加正则黑名单（config/hosts.json 的
    blocked_command_patterns 字段），与内置规则叠加生效。
    """
    cmd = command.strip()
    if not cmd:
        return "错误：命令不能为空。"
    for pattern in [*DANGEROUS_COMMAND_PATTERNS, *extra_blocked_patterns]:
        if _matches(pattern, cmd):
            return _deny(f"匹配黑名单规则 `{pattern}`")
    reason = _inspect_tokens(cmd)
    if reason:
        return _deny(reason)
    return None
