"""Local usage ledger. Store counts only, never prompts or credentials."""
import logging
import json
import uuid
from contextvars import ContextVar
from datetime import date
from functools import wraps
import re
from pydantic import BaseModel, Field, FiniteFloat
from ops_agent.storage import _get_conn


class Rate(BaseModel):
    input: FiniteFloat = Field(ge=0, le=1e8)
    output: FiniteFloat = Field(ge=0, le=1e8)
    cached: FiniteFloat | None = Field(default=None, ge=0, le=1e8)


class Policy(BaseModel):
    task_limit: FiniteFloat = Field(default=1, ge=0, le=1e6)
    day_limit: FiniteFloat = Field(default=10, ge=0, le=1e6)
    month_limit: FiniteFloat = Field(default=100, ge=0, le=1e6)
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

class BudgetError(RuntimeError):
    pass


_task = ContextVar("budget_task", default=None)


def budget_task(fn):
    @wraps(fn)
    async def run(*args, **kwargs):
        token = _task.set(uuid.uuid4().hex)
        try:
            return await fn(*args, **kwargs)
        finally:
            _task.reset(token)
    return run


def reserve(model, args):
    plan = policy()
    rate = plan.rates.get(model)
    if rate is None:
        raise BudgetError("请先在费用看板填写模型价格：" + model)
    # Conservative UTF-8 byte estimate, plus room for provider framing.
    size = len(json.dumps(args, ensure_ascii=False).encode()) + 1024
    unit = max(rate.input, rate.cached or 0)
    amount = (size * unit + args["max_tokens"] * rate.output) / 1e6
    day = date.today().isoformat()
    task = _task.get() or uuid.uuid4().hex
    rid = uuid.uuid4().hex
    with _get_conn() as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("""CREATE TABLE IF NOT EXISTS spend
            (id TEXT PRIMARY KEY, task TEXT, day TEXT, amount REAL, pending INTEGER)""")
        db.execute("CREATE INDEX IF NOT EXISTS spend_day ON spend(day)")
        db.execute("CREATE INDEX IF NOT EXISTS spend_task ON spend(task)")
        for label, condition, arg, cap in (
            ("任务", "task=?", task, plan.task_limit),
            ("每日", "day=?", day, plan.day_limit),
            ("每月", "day>=?", day[:7]+"-01", plan.month_limit),
        ):
            spent = db.execute("SELECT COALESCE(SUM(amount),0) FROM spend WHERE "+condition, (arg,)).fetchone()[0]
            if amount > 0 and spent + amount > cap:
                raise BudgetError(label + "预算不足，已暂停模型请求。请查看费用看板。")
        db.execute("INSERT INTO spend VALUES(?,?,?,?,1)", (rid,task,day,amount))
    return rid, rate


def settle(ticket, usage):
    if usage is None or usage.prompt_tokens is None or usage.completion_tokens is None:
        return  # Ambiguous outcome: retain the full reservation.
    rid, rate = ticket
    cached = getattr(getattr(usage, "prompt_tokens_details", None), "cached_tokens", 0) or 0
    prompt = max(0, usage.prompt_tokens)
    cached = min(prompt, max(0, cached))
    unit = rate.input if rate.cached is None else rate.cached
    amount = ((prompt-cached)*rate.input + cached*unit + max(0,usage.completion_tokens)*rate.output)/1e6
    with _get_conn() as db:
        db.execute("UPDATE spend SET amount=?,pending=0 WHERE id=? AND pending=1", (amount,rid))


async def completion(client, billing_key, **kwargs):
    kwargs.setdefault("max_tokens", 2048)
    ticket = reserve(billing_key, kwargs)
    response = await client.chat.completions.create(**kwargs)
    if not kwargs.get("stream"):
        settle(ticket, response.usage)
        return response

    async def chunks():
        async for chunk in response:
            if getattr(chunk, "usage", None) is not None:
                settle(ticket, chunk.usage)
            yield chunk
    return chunks()
