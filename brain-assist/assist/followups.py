# SPDX-License-Identifier: MPL-2.0
"""Follow-ups: «check again in 5 minutes and tell me» (SPEC §48).

The model calls `follow_up(action="create", check="…", minutes=5)`. After the
delay the server re-runs the SAME agent in the SAME conversation, unattended:

- the run is a detached chat turn, like the continuation after an approval
  (`autoresume`, SPEC §45.2): it answers a user-side entry of the timeline
  (`kind: follow_up`, «[Ricontrollo programmato] …») and keeps the
  conversation's history and agent;
- tools: the read-only built-ins of the approval continuation
  (`egress.AUTORESUME_TOOLS`, no egress, no built-in write, no device action)
  plus the agent's own MCP/OpenAPI tools; there every call that is not `read`
  asks the phone, `trusted` or not (`channel.auto_resume`): nobody is watching;
- the answer is a normal assistant message of the chat (streamed to a client
  that is looking at it) and a push «<agent>: <answer>» that opens the chat.

A follow-up may repeat (`every_minutes`) until a stop condition (`until`,
judged by the model, which then calls `follow_up(action="stop")`), a number
of runs (`max_runs`) or a total span — whichever comes first. The person
cancels it from the chat (the model calls `cancel`) or with
`POST /v1/followups/{id}/cancel`.

Why not a scheduled task (SPEC §20): a schedule is a standing job with its own
chat in «Attività pianificate», a cron spec and a 15-minute minimum; a
follow-up belongs to the conversation it was asked in, is minutes away and
ends by itself. Why not the unattended loop of `unattended.py`: it has no
conversation (the model would not know what «monitora» refers to), no agent
servers and no streaming to an open chat; the turn machinery has all three.

One worker loop (`FOLLOWUPS_WORKER`), state in SQLite (`FOLLOWUPS_STORE`):
a due follow-up is CLAIMED with a conditional update before it runs, so a
second loop cannot run it twice; a run left `running` by a restart is simply
run again (it only reads; writes went through approvals).
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import sqlite3
import threading
import time
import uuid
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional
from brain_core import sqlite_migrate as _sqlite_migrate

from fastapi import APIRouter, Depends, Query

from . import workers
from .auth import Principal, require_principal
from .egress import AUTORESUME_TOOLS
from .errors import ApiError
from .tool_core import ServerTool, ToolContext, register, report

log = logging.getLogger("brain-assist.followups")

NAME = "follow_up"
ACTIONS = ("create", "list", "cancel", "stop")
STATES = ("active", "done", "cancelled", "failed")
CHECK_CHARS = 500
UNTIL_CHARS = 200
NOTIFY_CHARS = 300
RESULT_CHARS = 600
NOTE_PREFIX = "[Ricontrollo programmato]"
# In the run: read-only, no egress (as the approval continuation) — plus the
# tool itself, so the model can stop a repeat whose condition is met.
RUN_TOOLS = tuple(AUTORESUME_TOOLS) + (NAME,)

DESCRIPTION = (
    "Check back later by yourself: after `minutes` (or `at` HH:MM) you run again in THIS chat "
    "with read-only tools, write what you find and the user gets a notification. Use it for "
    "«ricontrolla tra 10 minuti», «monitora e dimmi tra 5 minuti», «dimmi quando finisce». "
    "action=create needs `check` (what to look at and report); `every_minutes` repeats it, "
    "`until` is the stop condition, `max_runs` caps the checks. list shows the active ones, "
    "cancel stops one (id). Use it to look again at something later in this chat (a price, a status, "
    "a reply); not for a long task now (delegate_task, piano_lavoro) or a countdown (timer).")

PARAMETERS: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "action": {"type": "string", "enum": list(ACTIONS)},
        "check": {"type": "string", "description": "create: what to check and report, self-contained"},
        "minutes": {"type": "number", "description": "create: delay before the (first) check"},
        "at": {"type": "string", "description": "create: local time HH:MM instead of minutes"},
        "every_minutes": {"type": "number", "description": "create: repeat every N minutes"},
        "until": {"type": "string", "description": "create: stop repeating when this is true"},
        "max_runs": {"type": "integer", "description": "create: at most this many checks"},
        "id": {"type": "string", "description": "cancel: follow-up id"},
    },
    "required": ["action"],
}


# ── configuration ───────────────────────────────────────────────────────────

def _num(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, "") or default)
    except ValueError:
        return default


def clients() -> List[str]:
    raw = os.getenv("FOLLOWUPS_CLIENTS", "chat,app")
    return [c.strip().lower() for c in raw.split(",") if c.strip()]


def enabled() -> bool:
    return os.getenv("FOLLOWUPS_ENABLED", "1").strip().lower() not in ("0", "false", "no", "off")


def enabled_for(client: str) -> bool:
    return enabled() and (client or "").lower() in clients()


def offer(names: List[str], client: str) -> List[str]:
    """The tool list with `follow_up` LAST (after `timer`: prompt cache) for
    the clients that have a chat to post into and a push to ring."""
    names = [n for n in names if n != NAME]
    if enabled_for(client):
        names.append(NAME)
    return names


LIMIT_KEYS = ("max_active", "min_delay_s", "max_delay_s", "min_interval_s", "max_runs",
              "max_span_s")


def limits(user_id: str = "") -> Dict[str, float]:
    """Per-person limits: the defaults from the env, then the person's own
    line of `FOLLOWUPS_USER_LIMITS` (JSON `{"<user>": {"max_active": 10}}`)."""
    out = {"max_active": int(_num("FOLLOWUPS_MAX_ACTIVE", 5)),
           "min_delay_s": _num("FOLLOWUPS_MIN_DELAY_S", 60),
           "max_delay_s": _num("FOLLOWUPS_MAX_DELAY_S", 7 * 86400),
           "min_interval_s": _num("FOLLOWUPS_MIN_INTERVAL_S", 300),
           "max_runs": int(_num("FOLLOWUPS_MAX_RUNS", 24)),
           "max_span_s": _num("FOLLOWUPS_MAX_SPAN_S", 86400)}
    raw = os.getenv("FOLLOWUPS_USER_LIMITS", "").strip()
    if raw and user_id:
        try:
            mine = (json.loads(raw) or {}).get(user_id) or {}
        except (ValueError, AttributeError):
            log.error("FOLLOWUPS_USER_LIMITS is not valid JSON: ignored")
            mine = {}
        for k in LIMIT_KEYS:
            v = mine.get(k) if isinstance(mine, dict) else None
            if isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0:
                out[k] = int(v) if k in ("max_active", "max_runs") else float(v)
    return out


def run_timeout() -> float:
    return _num("FOLLOWUPS_RUN_TIMEOUT_S", 300)


# ── store ───────────────────────────────────────────────────────────────────

SCHEMA = [
    """CREATE TABLE IF NOT EXISTS followups (
        id TEXT PRIMARY KEY,
        owner TEXT NOT NULL,
        conversation_id TEXT NOT NULL,
        agent_id TEXT,
        agent_name TEXT,
        client TEXT,
        check_text TEXT NOT NULL,
        until_text TEXT,
        every_s REAL,
        max_runs INTEGER NOT NULL,
        runs INTEGER NOT NULL DEFAULT 0,
        next_run REAL,
        expires_at REAL,
        state TEXT NOT NULL,
        running INTEGER NOT NULL DEFAULT 0,
        end_reason TEXT,
        last_run_at REAL,
        last_status TEXT,
        last_result TEXT,
        principal TEXT NOT NULL,
        created_turn TEXT,
        created_at REAL NOT NULL,
        updated_at REAL NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS followup_runs (
        id TEXT PRIMARY KEY,
        followup_id TEXT NOT NULL,
        owner TEXT NOT NULL,
        n INTEGER NOT NULL,
        started REAL NOT NULL,
        finished REAL,
        status TEXT NOT NULL,
        message_id TEXT,
        result TEXT,
        error TEXT,
        notified INTEGER,
        tools TEXT)""",
    "CREATE INDEX IF NOT EXISTS followups_due ON followups(state, running, next_run)",
    "CREATE INDEX IF NOT EXISTS followups_owner ON followups(owner, state)",
    "CREATE INDEX IF NOT EXISTS followup_runs_f ON followup_runs(followup_id, started)",
]

_MIGRATIONS = [
    _sqlite_migrate.Migration(1, "base", fn=lambda c: [c.execute(s) for s in SCHEMA]),
    # SPEC §54.5: the WORK space of a follow-up (NULL = personal)
    _sqlite_migrate.Migration(2, "space_id", fn=lambda c: _sqlite_migrate.add_column(c, "followups", "space_id", "TEXT")),
]
_EXPECT = {"followups": ("id", "owner", "state", "space_id"), "followup_runs": ("id", "followup_id", "status")}


def default_path() -> str:
    explicit = os.getenv("FOLLOWUPS_STORE", "").strip()
    if explicit:
        return explicit[len("sqlite:///"):] if explicit.startswith("sqlite:///") else explicit
    hist = os.getenv("CHAT_HISTORY_STORE", "/data/history.sqlite")
    if hist.startswith("sqlite:///"):
        hist = hist[len("sqlite:///"):]
    return os.path.join(os.path.dirname(hist) or ".", "followups.sqlite")


class FollowUpStore:
    def __init__(self, path: str):
        self.path = path
        self._lock = threading.Lock()
        d = os.path.dirname(path)
        if d:
            os.makedirs(d, exist_ok=True)
        with self._conn() as c:
            c.execute("PRAGMA journal_mode=WAL")
            _sqlite_migrate.migrate(c, _MIGRATIONS, expect=_EXPECT)

    def _conn(self) -> sqlite3.Connection:
        c = sqlite3.connect(self.path, timeout=10)
        c.row_factory = sqlite3.Row
        return c

    def _rows(self, sql: str, args: Any = ()) -> List[Dict[str, Any]]:
        with self._conn() as c:
            return [dict(r) for r in c.execute(sql, args).fetchall()]

    def get(self, fid: str) -> Optional[Dict[str, Any]]:
        r = self._rows("SELECT * FROM followups WHERE id=?", (fid,))
        return r[0] if r else None

    def create(self, **f: Any) -> Dict[str, Any]:
        now = time.time()
        row = {"id": "fu_" + uuid.uuid4().hex[:12], "runs": 0, "running": 0, "state": "active",
               "created_at": now, "updated_at": now, **f}
        if not isinstance(row.get("principal"), str):
            row["principal"] = json.dumps(row.get("principal") or {})
        with self._lock, self._conn() as c:
            c.execute(f"INSERT INTO followups ({','.join(row)}) VALUES ({','.join('?' * len(row))})",
                      list(row.values()))
        return self.get(row["id"])  # type: ignore[return-value]

    def update(self, fid: str, **f: Any) -> Optional[Dict[str, Any]]:
        f["updated_at"] = time.time()
        with self._lock, self._conn() as c:
            c.execute(f"UPDATE followups SET {','.join(f'{k}=?' for k in f)} WHERE id=?",
                      [*f.values(), fid])
        return self.get(fid)

    def end(self, fid: str, state: str, reason: str) -> bool:
        """active -> done/cancelled/failed, once."""
        with self._lock, self._conn() as c:
            return c.execute("UPDATE followups SET state=?, end_reason=?, next_run=NULL, updated_at=? "
                             "WHERE id=? AND state='active'",
                             (state, reason, time.time(), fid)).rowcount == 1

    def for_owner(self, owner: str, cid: Optional[str] = None,
                  active_only: bool = True, space: Any = "*") -> List[Dict[str, Any]]:
        """`space`: "*" = every space of the person, None = the personal
        space, else one work space (SPEC §54.5)."""
        sql, args = "SELECT * FROM followups WHERE owner=?", [owner]
        if space is None:
            sql += " AND space_id IS NULL"
        elif space != "*":
            sql += " AND space_id=?"
            args.append(space)
        if cid:
            sql += " AND conversation_id=?"
            args.append(cid)
        if active_only:
            sql += " AND state='active'"
        return self._rows(sql + " ORDER BY created_at", args)

    def due(self, now: float) -> List[Dict[str, Any]]:
        return self._rows("SELECT * FROM followups WHERE state='active' AND running=0 "
                          "AND next_run IS NOT NULL AND next_run<=? ORDER BY next_run", (now,))

    def claim(self, fid: str, expected: float) -> bool:
        """Take a due follow-up for one run (persisted before it runs)."""
        with self._lock, self._conn() as c:
            return c.execute("UPDATE followups SET running=1, runs=runs+1, updated_at=? WHERE id=? "
                             "AND state='active' AND running=0 AND next_run=?",
                             (time.time(), fid, expected)).rowcount == 1

    def postpone(self, fid: str, when: float) -> None:
        with self._lock, self._conn() as c:
            c.execute("UPDATE followups SET next_run=?, updated_at=? WHERE id=? AND state='active' "
                      "AND running=0", (when, time.time(), fid))

    def recover(self) -> int:
        """At startup: runs cut by a restart are released (run again: a
        follow-up only reads; its writes went through approvals)."""
        with self._lock, self._conn() as c:
            n = c.execute("UPDATE followups SET running=0, last_status='interrupted' "
                          "WHERE running=1").rowcount
            c.execute("UPDATE followup_runs SET status='interrupted', finished=? WHERE status='running'",
                      (time.time(),))
        return n

    def add_run(self, fid: str, owner: str, n: int) -> str:
        rid = uuid.uuid4().hex[:16]
        with self._lock, self._conn() as c:
            c.execute("INSERT INTO followup_runs (id, followup_id, owner, n, started, status) "
                      "VALUES (?,?,?,?,?,?)", (rid, fid, owner, n, time.time(), "running"))
        return rid

    def finish_run(self, rid: str, **f: Any) -> None:
        if isinstance(f.get("tools"), list):
            f["tools"] = json.dumps(f["tools"])
        with self._lock, self._conn() as c:
            c.execute(f"UPDATE followup_runs SET {','.join(f'{k}=?' for k in f)} WHERE id=?",
                      [*f.values(), rid])

    def runs(self, fid: str, limit: int = 50) -> List[Dict[str, Any]]:
        out = self._rows("SELECT * FROM followup_runs WHERE followup_id=? ORDER BY started DESC LIMIT ?",
                         (fid, limit))
        for r in out:
            try:
                r["tools"] = json.loads(r.get("tools") or "[]")
            except ValueError:
                r["tools"] = []
        return out

    def delete_conversation(self, cid: str) -> int:
        with self._lock, self._conn() as c:
            ids = [r[0] for r in c.execute("SELECT id FROM followups WHERE conversation_id=?", (cid,))]
            for fid in ids:
                c.execute("DELETE FROM followup_runs WHERE followup_id=?", (fid,))
            return c.execute("DELETE FROM followups WHERE conversation_id=?", (cid,)).rowcount


_STORE: Dict[str, FollowUpStore] = {}


def store() -> FollowUpStore:
    path = default_path()
    st = _STORE.get(path)
    if st is None:
        st = _STORE[path] = FollowUpStore(path)
    return st


# ── views ───────────────────────────────────────────────────────────────────

def public(f: Dict[str, Any]) -> Dict[str, Any]:
    return {"id": f["id"], "conversation_id": f["conversation_id"], "agent_id": f.get("agent_id") or None,
            "agent_name": f.get("agent_name") or "", "check": f["check_text"],
            "until": f.get("until_text") or "", "every_s": f.get("every_s") or None,
            "max_runs": int(f["max_runs"]), "runs": int(f["runs"]), "next_run": f.get("next_run"),
            "expires_at": f.get("expires_at"), "state": f["state"], "running": bool(f.get("running")),
            "end_reason": f.get("end_reason") or None, "last_run_at": f.get("last_run_at"),
            "last_status": f.get("last_status"), "last_result": f.get("last_result") or "",
            "created_at": f["created_at"], "deep_link": f"brain://chat/{f['conversation_id']}"}


def _fmt_delay(s: float) -> str:
    s = max(0, int(round(s)))
    h, rest = divmod(s, 3600)
    m = rest // 60
    if h:
        return f"{h} h {m} min" if m else f"{h} h"
    return f"{m} min" if m else f"{s} s"


def _line(f: Dict[str, Any], now: float) -> str:
    when = f"in {_fmt_delay(float(f['next_run']) - now)}" if f.get("next_run") else "now"
    rep = f", every {_fmt_delay(float(f['every_s']))}, {f['runs']}/{f['max_runs']} done" if f.get("every_s") else ""
    until = f", until: {f['until_text']}" if f.get("until_text") else ""
    return f"- {f['id']}: «{f['check_text'][:80]}» next {when}{rep}{until}"


# ── the tool ────────────────────────────────────────────────────────────────

def _clean(raw: Any, n: int) -> str:
    return re.sub(r"\s+", " ", str(raw or "")).strip()[:n]


def _float(v: Any) -> Optional[float]:
    if v in (None, ""):
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if x == x else None          # NaN


def _at(raw: str, now: float) -> Optional[float]:
    """`HH:MM` (today, or tomorrow if already past) or an ISO local time, in
    the instance timezone."""
    from zoneinfo import ZoneInfo

    from .config import settings
    tz = ZoneInfo(settings().timezone)
    raw = raw.strip()
    m = re.fullmatch(r"(\d{1,2})[:.](\d{2})", raw)
    base = datetime.fromtimestamp(now, tz)
    if m:
        h, mi = int(m.group(1)), int(m.group(2))
        if h > 23 or mi > 59:
            return None
        t = base.replace(hour=h, minute=mi, second=0, microsecond=0)
        if t.timestamp() <= now:
            t += timedelta(days=1)
        return t.timestamp()
    try:
        t = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if t.tzinfo is None:
        t = t.replace(tzinfo=tz)
    return t.timestamp()


def _person(ctx: ToolContext) -> str:
    return ctx.principal.speaker or ctx.principal.user_id


def _snapshot(ctx: ToolContext, fid: str) -> Dict[str, Any]:
    """Who the run acts as: the person, never an approver token. In a shared
    conversation the turn's principal is the shared one: the run starts
    again from the person and `start_turn` narrows it the same way."""
    from . import spaces
    p = ctx.principal
    if p.speaker:
        # SPEC §54.5: in a work space the run starts again from the person and
        # is rebuilt in the space (`spaces.recheck`), never as the work scope
        return {"user_id": p.speaker, "scopes": [p.speaker], "declared_scope": p.speaker,
                "display_name": p.display_name, "token_name": f"followup:{fid}", **spaces.dump(p)}
    return {"user_id": p.user_id, "scopes": list(p.scopes), "declared_scope": p.declared_scope,
            "display_name": p.display_name, "token_name": f"followup:{fid}"}


def principal_of(f: Dict[str, Any]) -> Principal:
    try:
        d = json.loads(f.get("principal") or "{}")
    except ValueError:
        d = {}
    from . import spaces
    owner = f["owner"]
    p = Principal(user_id=d.get("user_id") or owner, scopes=tuple(d.get("scopes") or (owner,)),
                  token_name=d.get("token_name") or f"followup:{f['id']}",
                  declared_scope=d.get("declared_scope") or owner, unrestricted=False,
                  display_name=d.get("display_name") or "")
    if f.get("space_id"):
        p = spaces.stub(p, {"space_id": f["space_id"], "speaker": owner})
    return p


def _client(ctx: ToolContext) -> str:
    from .history import service as history
    try:
        return history.channel_of(ctx.session, ctx.channel)
    except Exception:  # noqa: BLE001
        return "chat"


async def handle(ctx: ToolContext, args: Dict[str, Any]) -> str:
    action = _clean(args.get("action"), 10).lower() or "create"
    if action not in ACTIONS:
        report(source="follow_up", err="invalid")
        return f"Unknown action {action!r}: use create, list, cancel or stop."
    st = store()
    now = time.time()
    own = (ctx.channel or {}).get("follow_up_id")
    person = _person(ctx)
    cid = (ctx.conversation or {}).get("id")
    if action == "list":
        rows = st.for_owner(person, cid)
        report(source="follow_up", results=len(rows))
        return ("Active follow-ups:\n" + "\n".join(_line(f, now) for f in rows)) if rows \
            else "No active follow-ups in this chat."
    if action in ("cancel", "stop"):
        fid = _clean(args.get("id"), 40) or (own or "")
        if not fid:
            rows = st.for_owner(person, cid)
            if len(rows) == 1:
                fid = rows[0]["id"]
        f = st.get(fid) if fid else None
        if f is None or f["owner"] != person or (cid and f["conversation_id"] != cid):
            rows = st.for_owner(person, cid)
            report(source="follow_up", err="not_found")
            return "No such active follow-up. " + ("Active: " + "; ".join(
                f"{x['id']} «{x['check_text'][:60]}»" for x in rows) if rows else "There are none here.")
        # inside its own run, `stop` = the stop condition is met
        state, reason = ("done", "condition") if own == f["id"] else ("cancelled", "user")
        if not st.end(f["id"], state, reason):
            report(source="follow_up", err="ended")
            return f"Follow-up {f['id']} had already ended."
        log.info("follow-up %s ended (%s) by the model", f["id"], reason)
        report(source="follow_up", results=1)
        if reason == "condition":
            return "Stopped: no more checks after this one. Now write your report."
        return f"Follow-up {f['id']} cancelled: no more checks."
    # create
    if own:
        report(source="follow_up", err="nested")
        return ("NOT created: you are inside a scheduled check; the server repeats it if it was "
                "asked. Report what you found (or call follow_up action=stop if the stop "
                "condition is met).")
    if not cid:
        report(source="follow_up", err="no_conversation")
        return "NOT created: follow-ups need a saved chat to post into, and this one is not saved."
    lim = limits(person)
    check = _clean(args.get("check"), CHECK_CHARS)
    if not check:
        report(source="follow_up", err="invalid")
        return "NOT created: say in `check` what to look at and report."
    at = _clean(args.get("at"), 40)
    if at:
        when = _at(at, now)
        if when is None:
            report(source="follow_up", err="invalid")
            return "NOT created: `at` must be HH:MM or an ISO date and time."
        delay = when - now
    else:
        minutes = _float(args.get("minutes"))
        if minutes is None:
            report(source="follow_up", err="invalid")
            return "NOT created: give `minutes` (or `at`)."
        delay = minutes * 60
    if delay < lim["min_delay_s"] or delay > lim["max_delay_s"]:
        report(source="follow_up", err="invalid")
        return (f"NOT created: the first check must be between {_fmt_delay(lim['min_delay_s'])} "
                f"and {_fmt_delay(lim['max_delay_s'])} from now.")
    every = _float(args.get("every_minutes"))
    every_s = every * 60 if every else None
    if every_s is not None and every_s < lim["min_interval_s"]:
        report(source="follow_up", err="too_frequent")
        return (f"NOT created: repeats must be at least {_fmt_delay(lim['min_interval_s'])} apart. "
                "Tell the user, and offer that interval.")
    cap = int(lim["max_runs"])
    try:
        max_runs = int(args.get("max_runs") or (cap if every_s else 1))
    except (TypeError, ValueError):
        max_runs = cap if every_s else 1
    max_runs = max(1, min(max_runs, cap)) if every_s else 1
    if len(st.for_owner(person)) >= lim["max_active"]:
        report(source="follow_up", err="too_many")
        return (f"NOT created: already {int(lim['max_active'])} active follow-ups. Tell the user; "
                "they can cancel one (follow_up action=list, then cancel).")
    fid_hint = "fu_" + uuid.uuid4().hex[:12]
    from . import spaces
    in_space = {"space_id": spaces.space_id(ctx.principal)} if spaces.space_id(ctx.principal) else {}
    f = st.create(**in_space, id=fid_hint, owner=person, conversation_id=cid, agent_id=ctx.agent_id or None,
                  agent_name=ctx.agent_name or "", client=_client(ctx), check_text=check,
                  until_text=_clean(args.get("until"), UNTIL_CHARS) or None, every_s=every_s,
                  max_runs=max_runs, next_run=now + delay,
                  expires_at=(now + delay + lim["max_span_s"]) if every_s else None,
                  principal=_snapshot(ctx, fid_hint), created_turn=ctx.turn_id)
    log.info("follow-up %s created by %s in %s (delay %.0fs, every %s, max %d)",
             f["id"], person, cid, delay, every_s, max_runs)
    wake()
    report(source="follow_up", results=1)
    rep = (f" Then every {_fmt_delay(every_s)}, at most {max_runs} checks"
           + (f", until: {f['until_text']}" if f.get("until_text") else "") + "." if every_s else "")
    return (f"Follow-up {f['id']} scheduled: first check in {_fmt_delay(delay)}.{rep} You will run "
            "again in this chat with read-only tools and the user gets a notification. Tell the "
            "user briefly; do NOT set a timer for it.")


TOOL = register(ServerTool(name=NAME, description=DESCRIPTION, parameters=PARAMETERS,
                           handler=handle, source="follow_up", timeout_s=5, ability="checking back later", idempotency="key", idem_when=lambda a: str(a.get("action") or "") not in ("list", "cancel", "stop")))


# ── one run ─────────────────────────────────────────────────────────────────

def _prompt(f: Dict[str, Any], n: int) -> str:
    # Stays Italian: it is stored as the user-side note of the chat (user-visible).
    rep = f" ({n}/{f['max_runs']})" if f.get("every_s") else ""
    parts = [f"{NOTE_PREFIX}{rep} Mi avevi chiesto di ricontrollare: {f['check_text']}",
             "Controlla ora con gli strumenti di sola lettura e riferisci in breve cosa hai trovato."]
    if f.get("until_text"):
        parts.append(f"Condizione per smettere: {f['until_text']}. Se è soddisfatta chiama "
                     "follow_up con action=stop, poi riferisci.")
    parts.append("Non eseguire modifiche: se serve un'azione, proponila (passa dall'approvazione).")
    return " ".join(parts)


def _clip(s: str, n: int) -> str:
    s = " ".join((s or "").split())
    return s if len(s) <= n else s[:n - 1] + "…"


async def _push(f: Dict[str, Any], text: str, ok: bool, last: bool,
                space: Optional[Dict[str, Any]] = None) -> bool:
    from . import notify
    from .speaker import speaker_name
    from .history import service as history
    who = (f.get("agent_name") or "").strip() or speaker_name(f["owner"])
    body = _clip(text, NOTIFY_CHARS) if ok else "Non sono riuscito a ricontrollare: " + _clip(text, 200)
    if last and f.get("every_s"):
        body += " (ultimo controllo)"
    payload = {"title": who, "body": body or who, "deep_link": history.deep_link(f["conversation_id"])}
    try:
        res = await notify.notify(f["owner"], payload, category="message", source="follow_up", app="chat",
                                  **({"space": space} if space else {}))
        return bool(res.delivered)
    except Exception:  # noqa: BLE001 — the answer is in the chat anyway
        log.exception("follow-up %s: notification failed", f["id"])
        return False


async def execute(fid: str) -> Optional[Dict[str, Any]]:
    """Run one claimed follow-up to its end (never raises)."""
    from . import orchestrator, spaces, turns
    from .auth import current_scope
    from .history import service as history
    st = store()
    f = st.get(fid)
    if f is None:
        return None
    n = int(f["runs"])
    rid = st.add_run(fid, f["owner"], n)
    cid = f["conversation_id"]
    status, text, error, mid, used = "ok", "", None, None, []
    run: Any = None
    # who writes in the conversation: the person, or — in a work space — the
    # work scope that owns it (SPEC §54.5)
    host = f["owner"]
    space = {"id": f["space_id"]} if f.get("space_id") else None
    try:
        p = principal_of(f)
        if space is not None:
            p = await current_scope(p)    # the membership of NOW (space.member_gone)
            host, space = p.user_id, spaces.notify_space(p)
        if not history.can_note(cid, host):
            raise ApiError(404, "followup.conversation_gone", "the conversation is gone")
        if space is None:
            p = await current_scope(p)
        prompt = _prompt(f, n)
        note = history.append_note(cid, host, prompt, "follow_up", role="user",
                                   extra={"event": {"type": "follow_up", "follow_up_id": fid,
                                                    "run": n, "max_runs": int(f["max_runs"])}})
        if note is None:
            raise ApiError(404, "followup.conversation_gone", "the conversation is gone")
        sess = orchestrator.get_session(p, None)
        sess.conversation_id = cid
        sess.client = f.get("client") or "chat"
        turn_id = "followup-" + uuid.uuid4().hex[:12]
        run = turns.TurnRun(turn_id, host, "chat", prompt, person=f["owner"], space=space)
        run.sess = sess
        run.notify_detached = False            # one push only: ours, below
        viewers = turns.viewers(host, cid)
        if viewers:
            run.conn = viewers[0]

        async def go():
            async def delta(t: str) -> None:
                await run.emit({"type": "text_delta", "turn_id": turn_id, "delta": t})

            async def stat(t: str) -> None:
                await run.emit({"type": "status", "turn_id": turn_id, "text": t})
            res = await orchestrator.start_turn(
                p, sess, prompt, turn_id=turn_id, t0=time.perf_counter(), on_delta=delta,
                on_status=stat, on_event=run.emit, conversation_id=cid, regenerate_of=note,
                client="chat", agent_id=f.get("agent_id") or None,
                # Nobody is watching: read-only built-ins, no egress; the agent's
                # servers stay, and there every non-read call asks the phone.
                channel={"client": sess.client, "auto_resume": True, "follow_up_id": fid},
                allowed_tools=RUN_TOOLS, agent_servers=True)
            await run.emit({"type": "text_done", "turn_id": turn_id, "text": res.text})
            await run.emit({"type": "done", "turn_id": turn_id, "conversation_id": res.conversation_id,
                            "message_id": res.message_id, "expect_followup": False,
                            "timings": res.timings})
            return res

        run.task = asyncio.create_task(go())
        res = await asyncio.wait_for(run.task, timeout=run_timeout())
        text, mid = res.text or "", res.message_id
        used = [t.get("name") for t in (res.timings or {}).get("tools") or [] if t.get("name")]
        if not text.strip():
            status, error = "failed", "empty answer"
    except asyncio.TimeoutError:
        status, error = "failed", f"timeout ({int(run_timeout())} s)"
    except ApiError as e:
        status, error = "failed", f"{e.code}: {e.message}"
    except Exception as e:  # noqa: BLE001 — a failure is reported, never lost
        log.exception("follow-up %s: run failed", fid)
        status, error = "failed", type(e).__name__
    finally:
        if run is not None:
            await turns.finish(run, "done" if status == "ok" else "error", error)
    now = time.time()
    cur = st.get(fid) or f
    gone = error is not None and ("conversation_gone" in error or "space.member_gone" in error)
    # what comes next: the model may have stopped it, the person cancelled it
    # «(ultimo controllo)» only when a repeat ran out (not when the model
    # stopped it or the person cancelled it: the answer says why)
    last = False
    if cur["state"] == "active":
        if gone:
            st.end(fid, "failed", "member_gone" if "member_gone" in (error or "") else "conversation_gone")
        elif not f.get("every_s") or n >= int(f["max_runs"]):
            st.end(fid, "done", "once" if not f.get("every_s") else "max_runs")
            last = True
        else:
            nxt = max(float(f.get("next_run") or now) + float(f["every_s"]), now + 1)
            if f.get("expires_at") and nxt > float(f["expires_at"]):
                st.end(fid, "done", "expired")
                last = True
            else:
                st.update(fid, next_run=nxt)
    st.update(fid, running=0, last_run_at=now, last_status=status,
              last_result=(text if status == "ok" else (error or ""))[:RESULT_CHARS])
    notified = None
    if not gone:
        notified = await _push(st.get(fid) or f, text if status == "ok" else (error or ""), status == "ok", last,
                               space=space)
    if status != "ok" and not gone and mid is None:
        # audit in the chat: the failed check is visible where it was asked
        history.append_note(cid, host, f"Ricontrollo non riuscito ({error}).", "follow_up_failed")
    st.finish_run(rid, finished=now, status=status, message_id=mid, result=text[:RESULT_CHARS],
                  error=error, notified=None if notified is None else int(notified), tools=sorted(set(used)))
    log.info("follow-up %s run %d: %s", fid, n, status)
    return st.get(fid)


async def tick(now: Optional[float] = None) -> List[str]:
    """Run every due follow-up, one at a time. A conversation with a turn
    streaming waits a little: the check answers after it."""
    from . import turns
    now = time.time() if now is None else now
    st = store()
    done = []
    for f in st.due(now):
        if turns.running(f["conversation_id"]) is not None:
            st.postpone(f["id"], now + 10)
            continue
        if not st.claim(f["id"], float(f["next_run"])):
            continue
        await execute(f["id"])
        done.append(f["id"])
    return done


_WAKE: Optional[asyncio.Event] = None
_LOOP: Optional[asyncio.Task] = None


def wake() -> None:
    if _WAKE is not None:
        _WAKE.set()


async def _loop() -> None:
    tick_s = max(1.0, _num("FOLLOWUPS_TICK_S", 5))
    while True:
        workers.beat("followups")
        try:
            await tick()
        except Exception:  # noqa: BLE001 - the loop must not die
            log.exception("follow-ups: tick failed")
        assert _WAKE is not None
        _WAKE.clear()
        try:
            await asyncio.wait_for(_WAKE.wait(), timeout=tick_s)
        except asyncio.TimeoutError:
            pass


def start_worker() -> None:
    """Lifespan: release runs cut by a restart, start the loop
    (`FOLLOWUPS_WORKER=0` turns it off; tests call tick)."""
    global _LOOP, _WAKE
    if not enabled():
        return
    try:
        n = store().recover()
        if n:
            log.warning("follow-ups: %d runs interrupted by a restart, run again", n)
    except Exception:  # noqa: BLE001
        log.exception("follow-ups: recovery")
    if os.getenv("FOLLOWUPS_WORKER", "1").strip().lower() in ("0", "false", "no", "off"):
        return
    if _LOOP is not None and not _LOOP.done():
        return
    _WAKE = asyncio.Event()
    try:
        _LOOP = workers.supervise("followups", _loop, stale_after=run_timeout() + 180, critical=False)
    except RuntimeError:
        return


async def stop_worker() -> None:
    global _LOOP
    if _LOOP is not None:
        _LOOP.cancel()
        try:
            await _LOOP
        except (asyncio.CancelledError, Exception):  # noqa: BLE001
            pass
        _LOOP = None


# ── REST API (the caller's own follow-ups only) ─────────────────────────────

router = APIRouter()


def _mine(fid: str, p: Principal) -> Dict[str, Any]:
    from . import spaces
    f = store().get(fid)
    if (f is None or f["owner"] != (p.speaker or p.user_id)
            or (f.get("space_id") or None) != spaces.space_id(p)):
        raise ApiError(404, "followup.not_found", "follow-up not found")
    return f


@router.get("/v1/followups")
async def list_followups(conversation_id: Optional[str] = None,
                         state: str = Query("active", pattern="^(active|all)$"),
                         p: Principal = Depends(require_principal)):
    from . import spaces
    rows = store().for_owner(p.speaker or p.user_id, conversation_id, active_only=state == "active",
                             space=spaces.space_id(p))
    return {"followups": [public(f) for f in rows], "limits": limits(p.speaker or p.user_id),
            "server_now": round(time.time(), 3)}


@router.get("/v1/followups/{fid}")
async def get_followup(fid: str, p: Principal = Depends(require_principal)):
    f = _mine(fid, p)
    return {**public(f), "runs_log": store().runs(fid)}


@router.post("/v1/followups/{fid}/cancel")
async def cancel_followup(fid: str, p: Principal = Depends(require_principal)):
    from .history import service as history
    f = _mine(fid, p)
    if not store().end(fid, "cancelled", "user"):
        raise ApiError(409, "followup.ended", "the follow-up has already ended")
    # audit in the chat it belongs to
    history.append_note(f["conversation_id"], p.user_id if f.get("space_id") else f["owner"],
                        f"Ricontrollo annullato: «{_clip(f['check_text'], 80)}».", "follow_up_cancelled")
    log.info("follow-up %s cancelled by its owner", fid)
    return public(store().get(fid) or f)
