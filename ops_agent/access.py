"""Single-operator console access. No ambient browser credentials.

登录限流与会话管理：
- 失败限流按 client_key（默认 request.client.host 直连 IP）分桶，单个来源
  60 秒窗口内连续失败 10 次即 429；仅当显式设置 OPSPILOT_TRUST_PROXY=1 时
  才读取 X-Forwarded-For 的首个 IP 作为来源键（反向代理部署时）。
- 保留一个更高的全局失败上限作为兜底：海量伪造 IP 也会在合计失败达到
  GLOBAL_FAILURE_LIMIT 时被整体拒绝，同时失败桶按窗口过期清理并限制桶总数，
  防止内存被刷爆。
- 登录成功会清除对应来源的失败记录；新增会话前先清理全部已过期会话，
  满容量时优先淘汰过期项、再淘汰最早项。
- sessions / failures 等共享状态均由线程锁保护。
- password() 缓存密码文件读取结果，按文件的 (mtime, size) 变化自动刷新。
"""
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
from collections import deque

from starlette.requests import HTTPConnection, Request
from starlette.responses import JSONResponse
from starlette.websockets import WebSocket

from ops_agent.config import PROJECT_ROOT

PASSWORD_FILE = PROJECT_ROOT / "config" / "console.secret"
sessions = {}
failures = {}            # client_key -> deque[monotonic 时间戳]（单来源限流）
all_failures = deque()   # 全部来源合计的失败时间戳（全局兜底上限）
alerts = deque()
seen = {}

# 登录限流与会话参数
LOGIN_FAILURE_LIMIT = 10      # 单个来源在窗口内允许的最大失败次数
GLOBAL_FAILURE_LIMIT = 100   # 所有来源合计的失败上限（防海量伪造 IP 耗尽内存）
FAILURE_WINDOW = 60          # 限流窗口（秒）
MAX_TRACKED_CLIENTS = 1000   # 失败桶数量上限（最久未活跃的桶优先丢弃）
MAX_SESSIONS = 32            # 并发会话容量

_lock = threading.RLock()
_password_cache = None       # (st_mtime_ns, st_size, value)


def password():
    value = os.getenv("OPSPILOT_ADMIN_PASSWORD", "")
    if not value:
        value = _read_password_file()
    if len(value) < 16:
        raise RuntimeError("OPSPILOT_ADMIN_PASSWORD must have at least 16 characters")
    return value


def _read_password_file() -> str:
    """读取密码文件并按 (mtime, size) 缓存；文件变化时自动重新读取。"""
    global _password_cache
    if not PASSWORD_FILE.exists():
        PASSWORD_FILE.parent.mkdir(parents=True, exist_ok=True)
        with os.fdopen(os.open(PASSWORD_FILE, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
            f.write(secrets.token_urlsafe(32))
    stat = PASSWORD_FILE.stat()
    if os.name == "posix" and stat.st_mode & 0o077:
        raise RuntimeError("console.secret permissions must be private")
    if _password_cache is not None:
        mtime, size, value = _password_cache
        if (stat.st_mtime_ns, stat.st_size) == (mtime, size):
            return value
    value = PASSWORD_FILE.read_text().strip()
    _password_cache = (stat.st_mtime_ns, stat.st_size, value)
    return value


def resolve_client_key(request: Request) -> str:
    """登录限流的来源键：默认取直连客户端 IP。

    仅当显式设置 OPSPILOT_TRUST_PROXY=1（确认部署在可信反向代理之后）时，
    才读取 X-Forwarded-For 的首个 IP，避免代理头被伪造绕过限流。
    """
    if os.getenv("OPSPILOT_TRUST_PROXY") == "1":
        forwarded = request.headers.get("x-forwarded-for", "")
        first_ip = forwarded.split(",")[0].strip()
        if first_ip:
            return first_ip
    client = request.client
    return client.host if client is not None else "unknown"


def allowed(connection):
    headers = connection.headers
    host = headers.get("host", "")
    scheme = "https" if connection.scope["scheme"] in ("https", "wss") else "http"
    origin = scheme + "://" + host
    remote = os.getenv("OPSPILOT_PUBLIC_ORIGIN", "").rstrip("/")
    local = re.fullmatch(r"(localhost|127[.]0[.]0[.]1|\[::1\])(:[0-9]{1,5})?", host)
    if len(headers.getlist("host")) != 1 or len(headers.getlist("origin")) > 1:
        return False
    if remote:
        if scheme != "https" or remote != origin or not os.getenv("OPSPILOT_ADMIN_PASSWORD"):
            return False
    elif not local:
        return False
    return headers.get("origin", "" if connection.scope["type"] == "websocket" else origin) == origin


def valid(token, host):
    with _lock:
        expiry, bound = sessions.get(token, (0, ""))
    return expiry > time.monotonic() and bound == host


def remove_session(token) -> None:
    with _lock:
        sessions.pop(token, None)


def limited(queue, count, now):
    while queue and queue[0] <= now - 60:
        queue.popleft()
    return len(queue) >= count


def _prune_failures(now: float) -> None:
    """清理过期时间戳与空桶；桶总数超限时淘汰最久未活跃的桶。"""
    with _lock:
        stale = []
        for key, bucket in failures.items():
            while bucket and bucket[0] <= now - FAILURE_WINDOW:
                bucket.popleft()
            if not bucket:
                stale.append(key)
        for key in stale:
            del failures[key]
        while len(failures) > MAX_TRACKED_CLIENTS:
            failures.pop(next(iter(failures)))


def _throttled(key: str, now: float) -> bool:
    with _lock:
        _prune_failures(now)
        bucket = failures.get(key)
        if bucket is not None and len(bucket) >= LOGIN_FAILURE_LIMIT:
            return True
        # 全局兜底：伪造海量 IP 的攻击者也会在合计失败达到更高上限时被整体拒绝
        while all_failures and all_failures[0] <= now - FAILURE_WINDOW:
            all_failures.popleft()
        return len(all_failures) >= GLOBAL_FAILURE_LIMIT


def _record_failure(key: str, now: float) -> None:
    with _lock:
        bucket = failures.pop(key, None)
        if bucket is None:
            bucket = deque()
        bucket.append(now)
        failures[key] = bucket  # 重新插入字典尾部：最近活跃的桶排在后面
        all_failures.append(now)


def _prune_sessions(now: float) -> None:
    """移除所有已过期的会话。"""
    with _lock:
        stale = [token for token, (expiry, _) in sessions.items() if expiry <= now]
        for token in stale:
            del sessions[token]


async def login(request: Request, client_key: str | None = None) -> JSONResponse:
    now = time.monotonic()
    if client_key is None:
        client_key = resolve_client_key(request)
    if _throttled(client_key, now):
        return JSONResponse({"detail": "Too many attempts"}, 429)
    supplied = await request.body()
    if not hmac.compare_digest(supplied, password().encode()):
        _record_failure(client_key, now)
        return JSONResponse({"detail": "Login failed"}, 401)
    token = secrets.token_urlsafe(32)
    with _lock:
        # 新增会话前先清理所有已过期会话；满容量时优先淘汰过期项（已清理），
        # 再淘汰最早项；同时清除该来源的失败记录。
        _prune_sessions(now)
        failures.pop(client_key, None)
        while len(sessions) >= MAX_SESSIONS:
            sessions.pop(next(iter(sessions)))
        sessions[token] = (now + 8 * 3600, request.headers["host"])
    return JSONResponse({"token": token}, headers={"Cache-Control": "no-store"})


def verify_alert(raw, headers):
    secret = os.getenv("OPSPILOT_WEBHOOK_SECRET", "")
    stamp = headers.get("x-opspilot-timestamp", "")
    if len(secret) < 32:
        return 503
    if not re.fullmatch("[0-9]{10}", stamp) or abs(time.time() - int(stamp)) > 120:
        return 401
    digest = hmac.new(secret.encode(), stamp.encode() + b"." + raw, "sha256").hexdigest()
    if not hmac.compare_digest(digest.encode(), headers.get("x-opspilot-signature", "").encode()):
        return 401
    now = time.monotonic()
    with _lock:
        if limited(alerts, 10, now):
            return 429
        alerts.append(now)
        for k in list(seen):
            if seen[k] <= now:
                del seen[k]
    try:
        obj = json.loads(raw)
        key = hashlib.sha256(json.dumps(obj, sort_keys=True).encode()).digest()
    except (ValueError, RecursionError):
        return 400
    with _lock:
        if key in seen:
            return 409
        seen[key] = now + 300
    return 200


class ConsoleGuard:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            return await self.app(scope, receive, send)
        conn = HTTPConnection(scope)
        path = scope["path"]
        ws = scope["type"] == "websocket"
        status = 403
        if allowed(conn):
            status = 200
            if ws:
                # The client offers a short-lived session token, never a URL parameter.
                protocols = scope.get("subprotocols", [])
                if len(protocols) != 2 or protocols[0] != "opspilot" or not valid(protocols[1], conn.headers["host"]):
                    status = 401
                else:
                    scope["session_expiry"] = sessions[protocols[1]][0]
            elif path in ("/api/login", "/api/webhook/alert") and scope["method"] == "POST":
                raw = bytearray()
                async for chunk in Request(scope, receive).stream():
                    if len(raw) + len(chunk) > 65536:
                        return await JSONResponse({"detail":"Request too large"}, 413)(scope,receive,send)
                    raw.extend(chunk)
                if path.endswith("/alert"):
                    status = verify_alert(bytes(raw), conn.headers)
                original = receive
                pending = True
                async def replay():
                    nonlocal pending
                    if not pending:
                        return await original()
                    pending = False
                    return {"type":"http.request", "body":bytes(raw), "more_body":False}
                receive = replay
            elif path == "/api" or path.startswith("/api/"):
                auth = conn.headers.get("authorization", "")
                token = auth[7:] if auth.startswith("Bearer ") else ""
                if not valid(token, conn.headers["host"]):
                    status = 401
        if status != 200:
            if ws:
                return await WebSocket(scope, receive, send).close(code=1008)
            return await JSONResponse({"detail":"Request denied"}, status)(scope,receive,send)
        async def guarded_send(message):
            if message["type"] == "http.response.start":
                message["headers"] = list(message["headers"]) + [
                    (b"x-frame-options",b"DENY"), (b"x-content-type-options",b"nosniff"),
                    (b"cache-control",b"no-store")]
            await send(message)
        await self.app(scope, receive, guarded_send)
