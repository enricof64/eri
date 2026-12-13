# SPDX-License-Identifier: AGPL-3.0-only
"""Agent autonomy, aliases and consult opt-in (SPEC §264, docs/design/2026-11-16-agent-evolution.md).

All of it lives in `agents.meta` (no column): absent = today's behaviour (`off`, no alias,
not callable, may not consult, no budget). Nothing here is writable by a tool the model can
call: the fields are changed only by `PATCH /v1/agents/{id}` (an authenticated person who may
edit the agent) and are never read from conversation or tool-result text.

Autonomy levels (what an UNATTENDED run of the agent, i.e. a schedule, may do):

| level     | tools in the run                                | writes                                   |
|-----------|-------------------------------------------------|------------------------------------------|
| `off`     | as before (MyGPT; a schedule keeps today's flow) | owner approval card, as today            |
| `read`    | read-only tools ONLY (`readOnlyHint`)           | impossible: not offered, refused at call |
| `inbox`   | `read` + the three inbox tools (SPEC §880)      | only `task_add`, `journal_note` and      |
|           |                                                 | `ticket_open`, capped; any other write   |
|           |                                                 | is a proposal, as for `propose`          |
| `propose` | read + write tools                              | a write is NEVER executed: it becomes a  |
|           |                                                 | row of `agent_proposals` the person      |
|           |                                                 | approves or rejects                      |
| `act`     | like `propose` (see `ACT_ENV`)                  | no executor yet: same as `propose`       |

`act` needs an inverse the undo log can run; the undo log is still «record, never undo»
(SPEC §235), so `act` is accepted only with `AGENT_AUTONOMY_ACT=1` and behaves as `propose`.
"""
from __future__ import annotations

import os
import re
import time
from typing import Any, Dict, List, Optional

from ..errors import ApiError

LEVELS = ("off", "read", "inbox", "propose", "act")
INBOX_ENV = "SCHEDULES_INBOX"                   # SPEC §880: the `inbox` level and the per-job classes at all (default off)
ACT_ENV = "AGENT_AUTONOMY_ACT"                 # accept `act` at all (default off)
ACT_SPACE_ENV = "AGENT_AUTONOMY_SPACE_ACT"      # a space manager may set `act` (admin opt-in)
ALIAS_RX = re.compile(r"^[a-z0-9][a-z0-9_-]{1,23}$")
RESERVED_ALIASES = frozenset({"eri", "all", "everyone", "here", "channel", "me", "ai", "agent", "assistant"})
MENTION_RX = re.compile(r"^\s*@([A-Za-z0-9][A-Za-z0-9_-]{1,23})\b[ \t:,;-]*")
MAX_BUDGET = 100000.0

# per-run caps of an autonomous run (steps, wall clock, tokens); each can only go down by env
CAPS = {"steps": 8, "runtime_s": 600, "tokens": 60000}


def _flag(name: str) -> bool:
    return os.getenv(name, "").strip().lower() in ("1", "true", "yes", "on")


def act_enabled() -> bool:
    return _flag(ACT_ENV)


def inbox_enabled() -> bool:
    return _flag(INBOX_ENV)


def caps() -> Dict[str, float]:
    out = dict(CAPS)
    for k, env in (("steps", "AGENT_AUTONOMY_MAX_STEPS"), ("runtime_s", "AGENT_AUTONOMY_MAX_RUNTIME_S"),
                   ("tokens", "AGENT_AUTONOMY_MAX_TOKENS")):
        try:
            v = float(os.getenv(env, ""))
        except ValueError:
            continue
        if v > 0:
            out[k] = min(out[k], v)
    return out


def level_of(meta: Any) -> str:
    """The level stored on an agent; anything unknown or malformed is `off`."""
    v = (meta or {}).get("autonomy") if isinstance(meta, dict) else None
    return v if v in LEVELS else "off"


def effective(meta: Any) -> str:
    """The level a run is held to. `act` without the flag is `propose` (never wider than the stored value)."""
    lv = level_of(meta)
    if lv == "act" and not act_enabled():
        return "propose"
    if lv == "inbox" and not inbox_enabled():
        return "read"                       # a stored `inbox` with the switch off is held below what it asks for
    return lv


def is_autonomous(level: Any) -> bool:
    return level in ("read", "inbox", "propose", "act")


def clean_level(raw: Any, acc: Any, current: str) -> str:
    """Validated level for a PATCH by `acc` (a `history.Access`). Raising to `act` is for an install admin
    with the flag on, and inside a work space only for a space manager who is also an admin with the
    space opt-in; every other change is limited to `off`/`read`/`propose`."""
    if raw is None:
        return "off"
    lv = str(raw).strip().lower()
    if lv not in LEVELS:
        raise ApiError(422, "agents.autonomy_invalid", "autonomy must be off, read, inbox, propose or act")
    if lv == "inbox" and lv != current and not inbox_enabled():
        raise ApiError(422, "agents.autonomy_inbox_disabled", "the «inbox» level is not enabled on this server")
    if lv == "act" and lv != current:
        if not act_enabled():
            raise ApiError(422, "agents.autonomy_act_disabled", "the «act» level is not enabled on this server")
        if not bool(getattr(acc, "admin", False)):
            raise ApiError(403, "agents.autonomy_act_forbidden", "only an administrator can set «act»")
        if getattr(acc, "space_id", None) is not None and not (
                bool(getattr(acc, "manager", False)) and _flag(ACT_SPACE_ENV)):
            raise ApiError(403, "agents.autonomy_act_forbidden",
                           "«act» in a work space needs an administrator opt-in")
    return lv


def clean_alias(raw: Any) -> Optional[str]:
    if raw is None or str(raw).strip() == "":
        return None
    a = str(raw).strip().lstrip("@").lower()
    if not ALIAS_RX.match(a) or a in RESERVED_ALIASES:
        raise ApiError(422, "agents.alias_invalid",
                       "an alias is 2-24 letters, digits, - or _, not a reserved word")
    return a


def clean_budget(raw: Any) -> Optional[Dict[str, Any]]:
    """`{"monthly": number>0}` or None (no cap). Money in the currency of the paid model it is spent on."""
    if raw in (None, {}, ""):
        return None
    if not isinstance(raw, dict):
        raise ApiError(422, "agents.budget_invalid", "budget must be an object")
    try:
        m = float(raw.get("monthly"))
    except (TypeError, ValueError):
        raise ApiError(422, "agents.budget_invalid", "budget.monthly must be a number")
    if not (0 < m <= MAX_BUDGET):
        raise ApiError(422, "agents.budget_invalid", "budget.monthly must be above 0")
    return {"monthly": round(m, 4)}


def alias_taken(store: Any, owner: str, alias: str, space_id: Optional[str], skip: str = "") -> bool:
    """Another agent of the same person/space already uses `alias` (archived ones too: a restore must not clash)."""
    for a in store.list([owner], include_public=False, archived=None, space_id=space_id):
        if a["id"] != skip and (a.get("meta") or {}).get("alias") == alias:
            return True
    return False


def clean_consult_limit(raw: Any) -> int:
    """A per-agent consult limit: an int >= 1 clipped to the ceiling; None, 0, junk -> 0 (= the global default)."""
    import os
    if raw is None or isinstance(raw, bool):
        return 0
    try:
        n = int(raw)
        cap = max(1, int(os.environ.get("CONSULT_MAX_PER_TURN_CAP", "10")))
    except (TypeError, ValueError):
        return 0
    return min(n, cap) if n >= 1 else 0


def with_agency(meta: Optional[Dict[str, Any]], data: Dict[str, Any], *, acc: Any, store: Any, owner: str,
                space_id: Optional[str], aid: str = "") -> Dict[str, Any]:
    """`meta` with the autonomy, alias, callable, can_consult and budget fields present in `data` applied."""
    out = dict(meta or {})
    if "autonomy" in data:
        lv = clean_level(data["autonomy"], acc, level_of(out))
        if lv == "off":
            out.pop("autonomy", None)
        else:
            out["autonomy"] = lv
    if "alias" in data:
        al = clean_alias(data["alias"])
        if al and alias_taken(store, owner, al, space_id, skip=aid):
            raise ApiError(409, "agents.alias_taken", "another agent already uses this alias")
        if al:
            out["alias"] = al
        else:
            out.pop("alias", None)
    for k in ("callable", "can_consult"):
        if k in data:
            if data[k]:
                out[k] = True
            else:
                out.pop(k, None)
    if "consult_per_turn" in data:          # SPEC §264.8: clipped to CONSULT_MAX_PER_TURN_CAP, null/0 = default
        n = clean_consult_limit(data["consult_per_turn"])
        if n:
            out["consult_per_turn"] = n
        else:
            out.pop("consult_per_turn", None)
    if "baseline_tools" in data and data["baseline_tools"] is not None:
        if data["baseline_tools"]:
            out.pop("baseline_tools", None)          # on is the default: nothing stored
        else:
            out["baseline_tools"] = False
    if "budget" in data:
        b = clean_budget(data["budget"])
        if b:
            out["budget"] = b
        else:
            out.pop("budget", None)
    if "caps" in data:                      # SPEC §425 (404 while no W5 flag is on)
        from . import caps
        out = caps.apply(out, data["caps"])
    return out


def public_fields(meta: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    m = meta or {}
    b = m.get("budget") if isinstance(m.get("budget"), dict) else None
    out = {"autonomy": level_of(m), "autonomy_effective": effective(m), "alias": m.get("alias") or None,
           "callable": bool(m.get("callable")), "can_consult": bool(m.get("can_consult")),
           "budget": {"monthly": b.get("monthly")} if b else None}
    if clean_consult_limit(m.get("consult_per_turn")):
        out["consult_per_turn"] = clean_consult_limit(m.get("consult_per_turn"))     # only when set (§264.8)
    from . import caps
    c = caps.public(m)                      # SPEC §425: only while a W5 flag is on and something is set
    if c:
        out["caps"] = c
    return out


def mention(text: str) -> Optional[tuple]:
    """(alias, rest of the text) when `text` starts with `@alias`, else None."""
    m = MENTION_RX.match(text or "")
    if not m:
        return None
    return m.group(1).lower(), (text[m.end():]).strip()


# ── budget ──────────────────────────────────────────────────────────────────

def spent_month(agent_id: str) -> float:
    """What this agent's autonomous runs spent on paid models this month (`paid_usage`, SPEC §200)."""
    from .. import paid_models
    rows = paid_models._q("SELECT COALESCE(SUM(amount),0) AS s FROM paid_usage WHERE source='agent_run' "
                          "AND ref=? AND ts>=?", (agent_id, paid_models.month_start()))
    return float(rows[0]["s"]) if rows else 0.0


def budget_block(agent: Dict[str, Any], model: Optional[str], person: str) -> Optional[str]:
    """Why an autonomous run must not start (the one line the agent posts), or None. Checks the agent's own
    monthly cap, then the provider's and the person's (`paid_models.ensure_budget`) for a paid model."""
    from .. import paid_models
    b = (agent.get("meta") or {}).get("budget")
    if isinstance(b, dict) and b.get("monthly") and paid_models.is_paid(model):
        if spent_month(agent["id"]) >= float(b["monthly"]):
            return "monthly budget of this agent used up"
    if model and paid_models.is_paid(model):
        try:
            paid_models.ensure_budget(model, person)
        except ApiError as e:
            return e.message
    return None


def record_usage(agent_id: str, person: str, model: Optional[str], usage: Dict[str, Any], run_id: str) -> None:
    from .. import paid_models
    if model and paid_models.is_paid(model):
        u = paid_models.split_usage(usage)
        paid_models.record(person, model, "agent_run", agent_id, u["input"], u["output"],
                           u["cache_read"], u["cache_write"])


# ── proposals ───────────────────────────────────────────────────────────────

MAX_PENDING = 20             # per agent: past it the run is told the queue is full
PROPOSAL_ARGS_CHARS = 4000


def add_proposal(store: Any, agent_id: str, owner: str, space_id: Optional[str], person: str, server_id: str,
                 tool: str, args: Dict[str, Any], label: str, run_id: str) -> Optional[Dict[str, Any]]:
    """A pending write waiting for a person. None when the agent's queue is full or the same call is
    already waiting (the run is told, nothing is executed either way)."""
    import json
    raw = json.dumps(args or {}, ensure_ascii=False, sort_keys=True)
    if len(raw) > PROPOSAL_ARGS_CHARS:
        return None
    pend = store.proposals(agent_id=agent_id, status="pending")
    if len(pend) >= MAX_PENDING or any(p["server_id"] == server_id and p["tool"] == tool and p["args"] == raw
                                       for p in pend):
        return None
    row = store.add_proposal({"agent_id": agent_id, "owner": owner, "space_id": space_id, "person": person,
                              "server_id": server_id, "tool": tool, "args": raw, "label": label[:200],
                              "run_id": run_id, "created": time.time()})
    from . import proposals_inbox      # SPEC §423: one push per run, behind AGENT_PROPOSALS_PUSH (off = nothing)
    proposals_inbox.schedule_push(store, agent_id, person or owner, space_id, run_id)
    return row


def proposal_public(r: Dict[str, Any]) -> Dict[str, Any]:
    import json
    try:
        args = json.loads(r.get("args") or "{}")
    except ValueError:
        args = {}
    from .. import approvals
    return {"id": r["id"], "agent_id": r["agent_id"], "label": r.get("label") or r["tool"],
            "tool": r["tool"], "params": approvals.redact_params(args), "status": r["status"],
            "created": r["created"], "decided_at": r.get("decided_at"), "result": (r.get("result") or "")[:600]}


def digest_lines(store: Any, owner: str, space_id: Optional[str] = None, limit: int = 8) -> List[str]:
    """«Waiting for you» lines for the morning digest: pending proposals of this person's agents."""
    rows = [r for r in store.proposals(owner=owner, status="pending") if (r.get("space_id") or None) == space_id]
    names = {a["id"]: a["name"] for a in store.list([owner], include_public=False, archived=None, space_id="*")}
    return [f"{names.get(r['agent_id'], 'agent')}: {r.get('label') or r['tool']}" for r in rows[:limit]]
