"""Single-use grants shared by OpsAgent and its private stdio child."""
import hashlib
import hmac
import json
import secrets
import threading
import time

SENSITIVE_TOOLS = frozenset({"restart_service", "restart_docker_container", "run_ssh_command"})
KEY_ENV = "OPSPILOT_SESSION_KEY"
TTL = 60


def _signature(key, name, args, stamp, nonce):
    payload = json.dumps([name, {"host": "", **args}, stamp, nonce], sort_keys=True)
    return hmac.new(key.encode(), payload.encode(), hashlib.sha256).hexdigest()


def grant(key, name, args):
    stamp = int(time.time())
    nonce = secrets.token_hex(16)
    return {"opsApproval": [stamp, nonce, _signature(key, name, args, stamp, nonce)]}


class ApprovalGate:
    def __init__(self, key):
        self.key = key
        self.used = {}
        self.lock = threading.Lock()

    def consume(self, name, args, proof):
        if not self.key or not isinstance(proof, list) or len(proof) != 3:
            return False
        stamp, nonce, signature = proof
        if type(stamp) is not int or not isinstance(nonce, str) or len(nonce) != 32:
            return False
        if not isinstance(signature, str) or not signature.isascii():
            return False
        expected = _signature(self.key, name, args, stamp, nonce)
        if not hmac.compare_digest(expected, signature):
            return False
        with self.lock:
            now = int(time.time())
            if not 0 <= now - stamp < TTL or nonce in self.used:
                return False
            self.used = {n: expires for n, expires in self.used.items() if expires > now}
            self.used[nonce] = stamp + TTL
            return True
