# SPDX-License-Identifier: MPL-2.0
"""In-chat timers (SPEC §33): the `timer` server tool, its store, the REST API
and the loop that ends them.

The model calls `timer(action="start", label="Pasta", seconds=540)`. The
server stores the timer with a SERVER end time (`ends_at`, UTC epoch) and the
answer carries it (`done.timers`, the message metadata), so every client
shows the same countdown as a card in the message; reopening the chat shows
the time left or «finished».

ONE alarm only (owner decision, 2026-10-12):
- the client declared the phone tool `set_timer` (Android apps): the server
  ALSO sends a `set_timer` device action with the same label and length —
  the phone's Clock app rings, the card is only a view. `phone` records the
  outcome; nothing else rings at the end;
- no phone in the loop (web chat, WhatsApp, a phone that refused the
  action): the card IS the timer. At the end the server sends ONE
  notification through `notify()` (UnifiedPush, WhatsApp for a WhatsApp
  timer); an open web chat also rings in the browser.

The phone's answer is HONEST (owner decision, 2026-10-12): Android blocks
activity starts from the background, so an app that got the action while
not on screen answers `deferred` instead of `ok` (`phone` = 2). Then the
card is still the timer — the end push is sent — UNLESS the app later
starts the Clock timer itself (the user came back, or tapped its «tap to
start» notification) and the server ACCEPTS that with
`POST /v1/timers/{id}/phone {"state": "set"}`. The server says yes only
while the timer runs with at least `PHONE_MIN_LEFT_S` left (the app starts
the Clock only after that yes, with the server's remaining time), and the
end sweep only picks timers already past their end: a timer is either
confirmed in time (Clock rings, no push) or not (push) — exactly one alert.

Phone-backed timers cannot be paused or extended from the card (the Clock
app owns them); the card's «cancel» only closes the card.

Offered to the chat clients and WhatsApp (`TIMER_CLIENTS`), AFTER `ask_user`
(prompt cache). Where it is offered, the device tool `set_timer` is hidden
from the model: the card already sets it.
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import sqlite3
import threading
import time
import uuid
from typing import Any, Dict, Iterable, List, Optional
from brain_core import sqlite_migrate as _sqlite_migrate

from fastapi import APIRouter, Body, Depends, Query

from .auth import Principal, require_principal
from .errors import ApiError
from .tool_core import ServerTool, ToolContext, current_call_id, register, report
from . import workers

log = logging.getLogger("brain-assist.timers")

NAME = "timer"
DEVICE_TOOL = "set_timer"
MAX_SECONDS = 86400
LABEL_CHARS = 40
NOTE_CHARS = 200
MAX_ACTIVE = 20               # per conversation (or per person outside one)
ACTIONS = ("start", "list", "cancel", "add")
STATES = ("running", "paused", "done", "cancelled")
# `phone` column: NULL = not asked / no answer yet, then:
PHONE_FAILED, PHONE_SET, PHONE_DEFERRED = 0, 1, 2
PHONE_STATES = {"failed": PHONE_FAILED, "set": PHONE_SET, "deferred": PHONE_DEFERRED}
PHONE_NAMES = {v: k for k, v in PHONE_STATES.items()}
# a deferred Clock timer is accepted only with this much time left (the app
# needs a moment to start it; the end sweep must not race it)
PHONE_MIN_LEFT_S = 10

DESCRIPTION = (
    "Timer shown in the chat as a live countdown card. action=start with label (e.g. Pasta) and "
    "seconds starts one (several can run); on the phone it also sets the Clock timer, so it "
    "rings even with the app closed. list shows the running ones, cancel stops one (id or "
    "label), add adds seconds.")

PARAMETERS: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "action": {"type": "string", "enum": list(ACTIONS)},
        "label": {"type": "string", "description": "short name, e.g. Pasta"},
        "seconds": {"type": "integer", "description": "start: length; add: seconds to add"},
        "note": {"type": "string", "description": "optional, shown when it ends"},
        "id": {"type": "string", "description": "cancel/add: timer id"},
    },
    "required": ["action"],
}


# ── configuration ───────────────────────────────────────────────────────────

def clients() -> List[str]:
    raw = os.getenv("TIMER_CLIENTS", "chat,app,whatsapp")
    return [c.strip().lower() for c in raw.split(",") if c.strip()]


def enabled_for(client: str) -> bool:
    return (client or "").lower() in clients()


def offer(names: List[str], client: str) -> List[str]:
    """The tool list with `timer` LAST for the clients that show it."""
    names = [n for n in names if n != NAME]
    if enabled_for(client):
        names.append(NAME)
    return names


def hide_device_timer(server_tools: List[str], device_tools: List[str],
                      agent: Any = None) -> List[str]:
    """`set_timer` out of the model's tools when `timer` is offered (and the
    turn's agent may use it): the card sets the phone timer itself."""
    if NAME in server_tools and (agent is None or agent.allows(NAME)):
        return [n for n in device_tools if n != DEVICE_TOOL]
    return device_tools


# ── store ───────────────────────────────────────────────────────────────────

SCHEMA = [
    """CREATE TABLE IF NOT EXISTS timers (
        id TEXT PRIMARY KEY,
        owner TEXT NOT NULL,
        person TEXT NOT NULL,
        conversation_id TEXT,
        message_id TEXT,
        turn_id TEXT,
        channel TEXT,
        label TEXT NOT NULL,
        note TEXT,
        duration_s INTEGER NOT NULL,
        started_at REAL NOT NULL,
        ends_at REAL,
        remaining_s REAL,
        state TEXT NOT NULL,
        phone INTEGER,
        fired_at REAL,
        created_at REAL NOT NULL,
        updated_at REAL NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS timers_conv ON timers(conversation_id, created_at)",
    "CREATE INDEX IF NOT EXISTS timers_due ON timers(state, ends_at)",
]

_MIGRATIONS = [_sqlite_migrate.Migration(1, "base", fn=lambda c: [c.execute(s) for s in SCHEMA])]
_EXPECT = {"timers": ("id", "owner", "person", "state", "ends_at", "remaining_s")}


def default_path() -> str:
    explicit = os.getenv("TIMERS_STORE", "").strip()
    if explicit:
        return explicit[len("sqlite:///"):] if explicit.startswith("sqlite:///") else explicit
    hist = os.getenv("CHAT_HISTORY_STORE", "/data/history.sqlite")
    if hist.startswith("sqlite:///"):
        hist = hist[len("sqlite:///"):]
    return os.path.join(os.path.dirname(hist) or ".", "timers.sqlite")


class TimerStore:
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

    def get(self, tid: str) -> Optional[Dict[str, Any]]:
        with self._conn() as c:
            r = c.execute("SELECT * FROM timers WHERE id=?", (tid,)).fetchone()
        return dict(r) if r else None

    def many(self, ids: Iterable[str]) -> Dict[str, Dict[str, Any]]:
        ids = [i for i in ids if i]
        if not ids:
            return {}
        q = ",".join("?" * len(ids))
        with self._conn() as c:
            rows = c.execute(f"SELECT * FROM timers WHERE id IN ({q})", ids).fetchall()
        return {r["id"]: dict(r) for r in rows}

    def create(self, **f: Any) -> Dict[str, Any]:
        now = time.time()
        row = {"id": "tmr_" + uuid.uuid4().hex[:12], "message_id": None, "phone": None,
               "fired_at": None, "remaining_s": None, "created_at": now, "updated_at": now,
               "started_at": now, **f}
        cols = ",".join(row)
        with self._lock, self._conn() as c:
            c.execute(f"INSERT INTO timers ({cols}) VALUES ({','.join('?' * len(row))})",
                      list(row.values()))
        return self.get(row["id"])  # type: ignore[return-value]

    def update(self, tid: str, **f: Any) -> Optional[Dict[str, Any]]:
        f["updated_at"] = time.time()
        sets = ",".join(f"{k}=?" for k in f)
        with self._lock, self._conn() as c:
            c.execute(f"UPDATE timers SET {sets} WHERE id=?", [*f.values(), tid])
        return self.get(tid)

    def by_conversation(self, cid: str) -> List[Dict[str, Any]]:
        with self._conn() as c:
            rows = c.execute("SELECT * FROM timers WHERE conversation_id=? ORDER BY created_at",
                             (cid,)).fetchall()
        return [dict(r) for r in rows]

    def active(self, owners: Iterable[str], cid: Optional[str] = None) -> List[Dict[str, Any]]:
        owners = list(owners)
        if not owners:
            return []
        q = ",".join("?" * len(owners))
        sql = (f"SELECT * FROM timers WHERE owner IN ({q}) AND state IN ('running','paused')")
        args: List[Any] = list(owners)
        if cid is not None:
            sql += " AND conversation_id=?"
            args.append(cid)
        with self._conn() as c:
            rows = c.execute(sql + " ORDER BY created_at", args).fetchall()
        return [dict(r) for r in rows]

    def due(self, now: float) -> List[Dict[str, Any]]:
        with self._conn() as c:
            rows = c.execute("SELECT * FROM timers WHERE state='running' AND ends_at<=?",
                             (now,)).fetchall()
        return [dict(r) for r in rows]

    def finish(self, tid: str, now: float) -> bool:
        """running -> done, once (the loop and a reader may race)."""
        with self._lock, self._conn() as c:
            n = c.execute("UPDATE timers SET state='done', fired_at=?, updated_at=? "
                          "WHERE id=? AND state='running'", (now, now, tid)).rowcount
        return n == 1

    def set_phone(self, tid: str, state: int, now: float,
                  min_left: float = 0.0) -> bool:
        """The phone's Clock timer state, only on a RUNNING timer (and, for
        `set`, with `min_left` seconds still to go): never after the end
        sweep took it, so a timer gets the push or the Clock, never both.
        A confirmed (`set`) timer only goes back to `failed`."""
        sql = "UPDATE timers SET phone=?, updated_at=? WHERE id=? AND state='running'"
        args: List[Any] = [state, now, tid]
        if state == PHONE_SET:
            sql += " AND ends_at>?"
            args.append(now + min_left)
        elif state == PHONE_DEFERRED:
            sql += " AND (phone IS NULL OR phone<>?)"
            args.append(PHONE_SET)
        with self._lock, self._conn() as c:
            return c.execute(sql, args).rowcount == 1

    def link_message(self, ids: Iterable[str], message_id: str) -> None:
        with self._lock, self._conn() as c:
            for tid in ids:
                c.execute("UPDATE timers SET message_id=? WHERE id=? AND message_id IS NULL",
                          (message_id, tid))

    def delete_conversation(self, cid: str) -> int:
        with self._lock, self._conn() as c:
            return c.execute("DELETE FROM timers WHERE conversation_id=?", (cid,)).rowcount


_STORE: Dict[str, TimerStore] = {}


def store() -> TimerStore:
    path = default_path()
    st = _STORE.get(path)
    if st is None:
        st = _STORE[path] = TimerStore(path)
    return st


# ── views ───────────────────────────────────────────────────────────────────

def phone_set(t: Dict[str, Any]) -> bool:
    """The phone's Clock app holds this timer (it rings, not the server)."""
    return t.get("phone") == PHONE_SET


def phone_state(t: Dict[str, Any]) -> Optional[str]:
    """`set` | `failed` | `deferred` | None (not asked / no answer)."""
    v = t.get("phone")
    return None if v is None else PHONE_NAMES.get(int(v), "failed")


def state_of(t: Dict[str, Any], now: Optional[float] = None) -> str:
    now = time.time() if now is None else now
    if t["state"] == "running" and t.get("ends_at") is not None and float(t["ends_at"]) <= now:
        return "done"          # the loop may be a second late: never show «0:00 running»
    return t["state"]


def remaining(t: Dict[str, Any], now: Optional[float] = None) -> int:
    now = time.time() if now is None else now
    st = state_of(t, now)
    if st == "running":
        return max(0, int(round(float(t["ends_at"]) - now)))
    if st == "paused":
        return max(0, int(round(float(t.get("remaining_s") or 0))))
    return 0


def public(t: Dict[str, Any], now: Optional[float] = None) -> Dict[str, Any]:
    """What clients receive: the end time is the server's, `server_now` lets
    a client with a wrong clock correct the countdown."""
    now = time.time() if now is None else now
    return {"id": t["id"], "label": t["label"], "note": t.get("note") or "",
            "duration_s": int(t["duration_s"]), "started_at": float(t["started_at"]),
            "ends_at": float(t["ends_at"]) if t.get("ends_at") is not None else None,
            "remaining_s": remaining(t, now), "state": state_of(t, now),
            # `phone`: true only when the Clock app rings; `phone_state` says why not
            "phone": None if t.get("phone") is None else phone_set(t),
            "phone_state": phone_state(t),
            "conversation_id": t.get("conversation_id"), "message_id": t.get("message_id"),
            "server_now": round(now, 3)}


def snapshot(t: Dict[str, Any]) -> Dict[str, Any]:
    """What the message metadata keeps (the live state comes from the store)."""
    return {"id": t["id"], "label": t["label"], "duration_s": int(t["duration_s"]),
            "started_at": float(t["started_at"])}


def for_message(refs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The live timers of a stored message (history API). A timer missing
    from the store (deleted) is shown as finished from its snapshot."""
    try:
        rows = store().many(r.get("id") for r in refs if isinstance(r, dict))
    except Exception:  # noqa: BLE001 - the history must load without the timers
        rows = {}
    now = time.time()
    out = []
    for r in refs:
        if not isinstance(r, dict) or not r.get("id"):
            continue
        t = rows.get(r["id"])
        if t is not None:
            out.append(public(t, now))
        else:
            out.append({**r, "note": "", "ends_at": None, "remaining_s": 0, "state": "done",
                        "phone": None, "server_now": round(now, 3)})
    return out


def refresh(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The turn's timers re-read (the phone outcome may have arrived)."""
    rows = store().many(t["id"] for t in items)
    return [public(rows[t["id"]]) if t["id"] in rows else t for t in items]


def fmt_duration(s: int) -> str:
    s = max(0, int(s))
    h, rest = divmod(s, 3600)
    m, sec = divmod(rest, 60)
    if h:
        return f"{h} h {m} min" if m else f"{h} h"
    if m:
        return f"{m} min {sec} s" if sec else f"{m} min"
    return f"{sec} s"


# ── the tool ────────────────────────────────────────────────────────────────

def _clean(raw: Any, n: int) -> str:
    return re.sub(r"\s+", " ", str(raw or "")).strip()[:n]


def _seconds(args: Dict[str, Any]) -> Optional[int]:
    total = 0.0
    seen = False
    for k, mul in (("seconds", 1), ("minutes", 60), ("hours", 3600)):
        v = args.get(k)
        if v in (None, ""):
            continue
        try:
            total += float(v) * mul
            seen = True
        except (TypeError, ValueError):
            return None
    return int(round(total)) if seen else None


def _owner(ctx: ToolContext) -> str:
    conv = ctx.conversation or {}
    return conv.get("owner") or ctx.principal.user_id


def _person(ctx: ToolContext) -> str:
    return ctx.principal.speaker or ctx.principal.user_id


def _scope(ctx: ToolContext) -> List[Dict[str, Any]]:
    """The active timers the tool can see: the conversation's, else the person's."""
    cid = (ctx.conversation or {}).get("id")
    rows = store().active([_owner(ctx)], cid)
    if cid is None:
        rows = [t for t in rows if t["person"] == _person(ctx)]
    return [t for t in rows if state_of(t) in ("running", "paused")]


def _find(ctx: ToolContext, args: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    rows = _scope(ctx)
    tid = _clean(args.get("id"), 40)
    if tid:
        return next((t for t in rows if t["id"] == tid), None)
    label = _clean(args.get("label"), LABEL_CHARS).lower()
    if label:
        hits = [t for t in rows if t["label"].lower() == label] or \
               [t for t in rows if label in t["label"].lower()]
        return hits[-1] if hits else None
    return rows[-1] if len(rows) == 1 else None


def _line(t: Dict[str, Any]) -> str:
    st = state_of(t)
    left = fmt_duration(remaining(t))
    what = {"running": f"{left} left", "paused": f"paused, {left} left"}.get(st, st)
    return f"- «{t['label']}» ({t['id']}): {what}" + (" [phone Clock timer]" if phone_set(t) else "")


def _channel(ctx: ToolContext) -> str:
    from .history import service as history
    try:
        return history.channel_of(ctx.session, ctx.channel)
    except Exception:  # noqa: BLE001
        return ""


async def _emit(ctx: ToolContext, t: Dict[str, Any]) -> None:
    if ctx.emit is not None:
        try:
            await ctx.emit({"type": "timer", "turn_id": ctx.turn_id, "timer": public(t)})
        except Exception:  # noqa: BLE001 - the card arrives with `done` anyway
            pass


def _note_turn(ctx: ToolContext, t: Dict[str, Any]) -> None:
    ctx.timers = [x for x in ctx.timers if x["id"] != t["id"]] + [public(t)]


async def handle(ctx: ToolContext, args: Dict[str, Any]) -> str:
    action = _clean(args.get("action"), 10).lower() or "start"
    if action not in ACTIONS:
        report(source="timer", err="invalid")
        return f"Unknown action {action!r}: use start, list, cancel or add."
    st = store()
    if action == "list":
        rows = _scope(ctx)
        report(source="timer", results=len(rows))
        return "Active timers:\n" + "\n".join(_line(t) for t in rows) if rows else "No active timers."
    if action == "start":
        secs = _seconds(args)
        if secs is None or not 1 <= secs <= MAX_SECONDS:
            report(source="timer", err="invalid")
            return f"Timer NOT started: seconds must be between 1 and {MAX_SECONDS}."
        if len(_scope(ctx)) >= MAX_ACTIVE:
            report(source="timer", err="too_many")
            return f"Timer NOT started: already {MAX_ACTIVE} active timers here; cancel one first."
        label = _clean(args.get("label"), LABEL_CHARS) or "Timer"
        now = time.time()
        sess = ctx.session
        phone = DEVICE_TOOL in (getattr(sess, "device_tools", None) or {})
        t = st.create(owner=_owner(ctx), person=_person(ctx),
                      conversation_id=(ctx.conversation or {}).get("id"), turn_id=ctx.turn_id,
                      channel=_channel(ctx), label=label, note=_clean(args.get("note"), NOTE_CHARS),
                      duration_s=secs, started_at=now, ends_at=now + secs, state="running")
        _note_turn(ctx, t)
        if phone:
            # timer_id/ends_at/server_now: an app in the background keeps them
            # to start the Clock later for the time LEFT (`POST .../phone`)
            ctx.device_requests.append({"name": DEVICE_TOOL, "timer_id": t["id"],
                                        "tool_call_id": current_call_id(),
                                        "args": {"seconds": secs, "label": label,
                                                 "timer_id": t["id"],
                                                 "ends_at": round(float(t["ends_at"]), 3),
                                                 "server_now": round(time.time(), 3)}})
        await _emit(ctx, t)
        report(source="timer", results=1)
        end = fmt_duration(secs)
        if phone:
            return (f"Timer «{label}» ({t['id']}) started: {end}, card shown in the chat; "
                    "setting it in the phone's Clock app too.")
        return (f"Timer «{label}» ({t['id']}) started: {end}. The user sees a countdown card and "
                "gets a notification when it ends.")
    t = _find(ctx, args)
    if t is None:
        rows = _scope(ctx)
        report(source="timer", err="not_found")
        return ("No such active timer. " + ("Active: " + "; ".join(
            f"«{x['label']}» ({x['id']})" for x in rows) if rows else "There are no active timers."))
    if action == "cancel":
        t = st.update(t["id"], state="cancelled", ends_at=None, remaining_s=None) or t
        _note_turn(ctx, t)
        report(source="timer", results=1)
        if phone_set(t):
            return (f"Timer card «{t['label']}» closed. The phone's Clock timer cannot be stopped "
                    "from here: tell the user to stop it in the Clock app.")
        return f"Timer «{t['label']}» cancelled."
    # add
    if phone_set(t):
        report(source="timer", err="phone")
        return ("This timer runs in the phone's Clock app: it cannot be changed from here. "
                "Start a new timer for the extra time, or tell the user to use the Clock app.")
    try:
        extra = int(args.get("seconds") or 60)
    except (TypeError, ValueError):
        extra = 60
    t = _add(t, extra)
    if t is None:
        report(source="timer", err="invalid")
        return f"Not changed: the timer would exceed {MAX_SECONDS} seconds."
    _note_turn(ctx, t)
    await _emit(ctx, t)
    report(source="timer", results=1)
    return f"Timer «{t['label']}»: {fmt_duration(remaining(t))} left now."


def _add(t: Dict[str, Any], extra: int) -> Optional[Dict[str, Any]]:
    if not 1 <= extra <= MAX_SECONDS or int(t["duration_s"]) + extra > MAX_SECONDS:
        return None
    st = store()
    if state_of(t) == "paused":
        return st.update(t["id"], duration_s=int(t["duration_s"]) + extra,
                         remaining_s=float(t.get("remaining_s") or 0) + extra)
    return st.update(t["id"], duration_s=int(t["duration_s"]) + extra,
                     ends_at=float(t["ends_at"]) + extra)


TOOL = register(ServerTool(name=NAME, description=DESCRIPTION, parameters=PARAMETERS,
                           handler=handle, source="timer", timeout_s=5, ability="chat timers", idempotency="key", idem_fields=("label", "seconds"), idem_when=lambda a: str(a.get("action") or "start") == "start"))


# ── the phone's answer to the `set_timer` action ────────────────────────────

def deferred(result: Any) -> bool:
    """The app could not start the Clock now (in the background) and will try
    when the user comes back: `{"ok": false, "result": {"deferred": true}}`."""
    return isinstance(result, dict) and result.get("deferred") is True


def device_outcome(timer_id: str, ok: bool, result: Any = None) -> Optional[Dict[str, Any]]:
    """Record the phone's answer (one alarm only): `set` silences the end push,
    `failed` / `deferred` keep it (a deferred start confirms later)."""
    state = PHONE_SET if ok else (PHONE_DEFERRED if deferred(result) else PHONE_FAILED)
    try:
        st = store()
        if not st.set_phone(timer_id, state, time.time()):
            log.info("timers: phone outcome for %s arrived after its end", timer_id)
        return st.get(timer_id)
    except Exception:  # noqa: BLE001
        log.exception("timers: phone outcome not recorded for %s", timer_id)
        return None


def outcome_text(ok: bool, error: Optional[str], result: Any = None) -> str:
    if ok:
        return " Done: the phone's Clock app timer is set and will ring."
    if deferred(result):
        return (" The chat app is in the background, so the phone's Clock timer is NOT set yet: "
                "it starts when the user reopens the app (a notification asks). Otherwise a "
                "notification is sent when the timer ends.")
    return (" The phone did NOT set its Clock timer (" + _clean(error, 120) + "): the card "
            "stays and a notification is sent when it ends.")


def link(items: List[Dict[str, Any]], message_id: Optional[str]) -> None:
    if not message_id or not items:
        return
    try:
        store().link_message([t["id"] for t in items], message_id)
    except Exception:  # noqa: BLE001 — never fail an answer already given
        log.exception("timers: not linked to message %s", message_id)


# ── the end ─────────────────────────────────────────────────────────────────

async def fire(t: Dict[str, Any]) -> None:
    """Notify the end of a timer without a phone Clock timer behind it
    (no answer, refused, or deferred and never started)."""
    if phone_set(t):
        return                      # the Clock app rings: never twice
    from . import notify
    from .history import service as history
    body = "Tempo scaduto." + (f" {t['note']}" if t.get("note") else "")
    payload: Dict[str, Any] = {"title": f"⏰ {t['label']}", "body": body,
                               "priority_hint": "critical"}
    if t.get("conversation_id"):
        payload["deep_link"] = history.deep_link(t["conversation_id"])
    channel = "whatsapp" if t.get("channel") == "whatsapp" else None
    try:
        await notify.notify(t["person"], payload, channel, category="reminder",
                            source="timer", app="chat")
    except Exception:  # noqa: BLE001
        log.exception("timers: end of %s not notified", t["id"])


async def sweep(now: Optional[float] = None) -> int:
    now = time.time() if now is None else now
    st = store()
    n = 0
    for t in st.due(now):
        if st.finish(t["id"], now):
            n += 1
            # re-read after the claim: the phone state is final once `done`
            await fire(st.get(t["id"]) or t)
    return n


_LOOP: Optional[asyncio.Task] = None


async def _loop() -> None:
    tick = max(0.2, float(os.getenv("TIMERS_TICK_S", "1") or 1))
    while True:
        workers.beat("timers")
        try:
            await sweep()
        except Exception:  # noqa: BLE001 - the loop must not die
            log.exception("timers: sweep failed")
        await asyncio.sleep(tick)


def start_worker() -> None:
    """Started in the lifespan (`TIMERS_WORKER=0` turns it off; tests call sweep)."""
    global _LOOP
    if os.getenv("TIMERS_WORKER", "1") in ("0", "false", "no"):
        return
    if _LOOP is not None and not _LOOP.done():
        return
    try:
        _LOOP = workers.supervise("timers", _loop, stale_after=180, critical=True)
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


# ── REST API ────────────────────────────────────────────────────────────────

router = APIRouter()


async def _visible(tid: str, p: Principal) -> Dict[str, Any]:
    """The timer if the caller can read its conversation (or owns it outside
    one); 404 otherwise, never 403."""
    from .history import service as history
    t = store().get(tid)
    if t is None:
        raise ApiError(404, "timer.not_found", "timer not found")
    acc = await history.access(p)
    if not acc.can_read(t["owner"]):
        raise ApiError(404, "timer.not_found", "timer not found")
    if t.get("conversation_id"):
        conv = history.store().get_conversation(t["conversation_id"])
        if conv is not None:
            try:
                await history.readable(conv["id"], p)
            except ApiError:
                raise ApiError(404, "timer.not_found", "timer not found")
            if conv.get("read_only"):
                t["_read_only"] = True
    elif t["person"] != (p.speaker or p.user_id) and t["owner"] != p.user_id:
        raise ApiError(404, "timer.not_found", "timer not found")
    return t


@router.get("/v1/timers")
async def list_timers(conversation_id: Optional[str] = None,
                      state: str = Query("active", pattern="^(active|all)$"),
                      p: Principal = Depends(require_principal)):
    """The caller's timers: one conversation's (all states with `state=all`),
    or the active ones everywhere it can read."""
    from .history import service as history
    st = store()
    now = time.time()
    if conversation_id:
        await history.readable(conversation_id, p)
        rows = st.by_conversation(conversation_id)
        if state == "active":
            rows = [t for t in rows if state_of(t, now) in ("running", "paused")]
    else:
        acc = await history.access(p)
        rows = [t for t in st.active(acc.owners) if state_of(t, now) in ("running", "paused")]
    return {"timers": [public(t, now) for t in rows], "server_now": round(now, 3)}


@router.get("/v1/timers/{tid}")
async def get_timer(tid: str, p: Principal = Depends(require_principal)):
    return public(await _visible(tid, p))


@router.post("/v1/timers/{tid}/phone")
async def phone_update(tid: str, body: Optional[Dict[str, Any]] = Body(None),
                p: Principal = Depends(require_principal)):
    """The phone's Clock timer AFTER the turn (`{"state": "set"|"failed"|
    "deferred"}`): an app that deferred `set_timer` (background) asks
    `set` BEFORE starting the Clock and starts it only on 200, for the
    time left by the returned `ends_at` / `server_now`. 409 = too late (the
    timer ended, was paused/cancelled, or has < PHONE_MIN_LEFT_S left): the
    end push stays. Only the person the timer belongs to (or its owner)."""
    t = await _visible(tid, p)
    if t.get("_read_only") or (t["owner"] != p.user_id and t["person"] != (p.speaker or p.user_id)):
        raise ApiError(404, "timer.not_found", "timer not found")
    raw = str((body or {}).get("state") or "").lower()
    if raw not in PHONE_STATES:
        raise ApiError(422, "timer.invalid", "state must be set, failed or deferred")
    st = store()
    if not st.set_phone(tid, PHONE_STATES[raw], time.time(), PHONE_MIN_LEFT_S):
        cur = st.get(tid) or t
        if raw == "set" and phone_set(cur) and state_of(cur) == "running":
            return public(cur)                      # a retry of a confirmed start
        raise ApiError(409, "timer.too_late", "the timer is not running long enough for the phone")
    log.info("timers: %s phone state %s after the turn", tid, raw)
    return public(st.get(tid) or t)


@router.post("/v1/timers/{tid}/{action}")
async def act(tid: str, action: str, body: Optional[Dict[str, Any]] = Body(None),
              p: Principal = Depends(require_principal)):
    """cancel | pause | resume | add (`{"seconds": 60}`). A phone-backed timer
    can only be cancelled (the card closes; the Clock app keeps its own)."""
    t = await _visible(tid, p)
    if t.get("_read_only"):
        raise ApiError(403, "timer.read_only", "the conversation is read-only")
    if action not in ("cancel", "pause", "resume", "add"):
        raise ApiError(404, "timer.unknown_action", "unknown action")
    now = time.time()
    cur = state_of(t, now)
    if cur in ("done", "cancelled"):
        raise ApiError(409, "timer.ended", "the timer has already ended")
    if action != "cancel" and phone_set(t):
        raise ApiError(409, "timer.phone", "this timer runs in the phone's Clock app")
    st = store()
    if action == "cancel":
        out = st.update(tid, state="cancelled", ends_at=None, remaining_s=None)
    elif action == "pause":
        if cur != "running":
            raise ApiError(409, "timer.not_running", "the timer is not running")
        out = st.update(tid, state="paused", remaining_s=max(0.0, float(t["ends_at"]) - now),
                        ends_at=None)
    elif action == "resume":
        if cur != "paused":
            raise ApiError(409, "timer.not_paused", "the timer is not paused")
        out = st.update(tid, state="running", ends_at=now + float(t.get("remaining_s") or 0),
                        remaining_s=None)
    else:
        try:
            extra = int((body or {}).get("seconds") or 60)
        except (TypeError, ValueError):
            raise ApiError(422, "timer.invalid", "seconds must be an integer")
        out = _add(t, extra)
        if out is None:
            raise ApiError(422, "timer.invalid", f"1..{MAX_SECONDS} seconds in total")
    return public(out or t)
