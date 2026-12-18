"""Single-operator console access. No ambient browser credentials."""
import hashlib
import hmac
import json
import os
import re
import secrets
import time
from collections import deque


from starlette.requests import HTTPConnection, Request
from starlette.responses import JSONResponse
from starlette.websockets import WebSocket

from ops_agent.config import PROJECT_ROOT

PASSWORD_FILE = PROJECT_ROOT / "config" / "console.secret"
sessions = {}
failures = deque()
alerts = deque()
seen = {}


def password():
    value = os.getenv("OPSPILOT_ADMIN_PASSWORD", "")
    if not value:
        if not PASSWORD_FILE.exists():
            PASSWORD_FILE.parent.mkdir(parents=True, exist_ok=True)
            with os.fdopen(os.open(PASSWORD_FILE, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
                f.write(secrets.token_urlsafe(32))
        if os.name == "posix" and PASSWORD_FILE.stat().st_mode & 0o077:
            raise RuntimeError("console.secret permissions must be private")
        value = PASSWORD_FILE.read_text().strip()
    if len(value) < 16:
        raise RuntimeError("OPSPILOT_ADMIN_PASSWORD must have at least 16 characters")
    return value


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
    expiry, bound = sessions.get(token, (0, ""))
    return expiry > time.monotonic() and bound == host


def limited(queue, count, now):
    while queue and queue[0] <= now - 60:
        queue.popleft()
    return len(queue) >= count


async def login(request: Request):
    now = time.monotonic()
    if limited(failures, 10, now):
        return JSONResponse({"detail": "Too many attempts"}, 429)
    supplied = await request.body()
    if not hmac.compare_digest(supplied, password().encode()):
        failures.append(now)
        return JSONResponse({"detail": "Login failed"}, 401)
    token = secrets.token_urlsafe(32)
    while len(sessions) >= 32:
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
