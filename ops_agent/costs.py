"""Local usage ledger. Store counts only, never prompts or credentials."""
import logging
import re
from pydantic import BaseModel, Field, FiniteFloat
from ops_agent.storage import _get_conn


class Rate(BaseModel):
    input: FiniteFloat = Field(ge=0, le=1e8)
    output: FiniteFloat = Field(ge=0, le=1e8)
    cached: FiniteFloat | None = Field(default=None, ge=0, le=1e8)


class Policy(BaseModel):
    economy: str = ""
    rates: dict[str, Rate] = Field(default_factory=dict)
    inspection: FiniteFloat | None = Field(default=None, ge=0, le=1e6)


def key(provider):
    return f"{provider.id}/{provider.model}"


def policy(new=None):
    with _get_conn() as db:
        db.execute("CREATE TABLE IF NOT EXISTS cost_policy (id INTEGER PRIMARY KEY, data TEXT)")
        if new is not None:
            db.execute("REPLACE INTO cost_policy VALUES (1, ?)", (new.model_dump_json(),))
        row = db.execute("SELECT data FROM cost_policy WHERE id=1").fetchone()
        return Policy.model_validate_json(row[0]) if row else Policy()


def route(store, question):
    # Only explicit, simple read queries qualify.
    if not re.fullmatch(r"(?:请|帮我)?(?:查看|列出|查询|显示|看看)?(?:主机列表|所有主机|有哪些主机|系统负载|磁盘使用率|内存使用率|容器列表|Docker状态|进程列表|监听端口|list hosts|list containers|disk usage)[?？。]?", question.strip(), re.I):
        return None
    p = policy()
    main = p.rates.get(key(store.get_active()))
    for candidate in store.providers.values():
        rate = p.rates.get(key(candidate))
        if key(candidate) == p.economy and main and rate and candidate.resolve_api_key():
            if rate.input <= main.input and rate.output <= main.output and (
                rate.input < main.input or rate.output < main.output
            ):
                return candidate
    return None


DDL = """CREATE TABLE IF NOT EXISTS cost_log (
    kind TEXT, model TEXT, baseline TEXT, calls INTEGER, prompt INTEGER,
    completion INTEGER, cached INTEGER, missing INTEGER,
    PRIMARY KEY(kind,model,baseline))"""


def record(kind, model="", baseline="", usage=None):
    try:
        cached = getattr(getattr(usage, "prompt_tokens_details", None), "cached_tokens", 0) or 0
        with _get_conn() as db:
            db.execute(DDL)
            db.execute("""INSERT INTO cost_log VALUES (?,?,?,1,?,?,?,?)
                ON CONFLICT(kind,model,baseline) DO UPDATE SET calls=calls+1,
                prompt=prompt+excluded.prompt, completion=completion+excluded.completion,
                cached=cached+excluded.cached, missing=missing+excluded.missing""",
                (kind, model, baseline or model, getattr(usage, "prompt_tokens", 0) or 0,
                 getattr(usage, "completion_tokens", 0) or 0, cached,
                 int(usage is None and kind != "local")))
    except Exception:
        logging.exception("Could not record usage")


def totals():
    with _get_conn() as db:
        db.execute(DDL)
        return [dict(r) for r in db.execute("SELECT * FROM cost_log ORDER BY calls DESC")]
