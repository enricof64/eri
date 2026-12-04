# SPDX-License-Identifier: AGPL-3.0-only
"""Suspended chat turns that survive a restart (SPEC §219; design
docs/design/2026-11-15-resilient-session-state.md, option (b)).

A turn that asks the phone for an action is suspended in memory
(`Session.pending`, a `TurnState`). A restart used to lose it: the phone's late
`action_result` got `action.unexpected`. Behind `ASSIST_SUSPENDED_TURNS=1`
(OFF by default: phase 0's counter `action_result_without_pending` says whether
it is worth having) the suspension is also written here, and the first
`action_result` that finds no live turn claims the row and resumes the turn.

What is stored, field by field, never pickled: the OpenAI-format `messages`, the
declared `tools`, the route's tool names, the pending calls (`name`, `args`, the
idempotency key of SPEC §218), the model, the step timeline, the binding of the
conversation and who asked. What is NOT stored: tokens, the principal (it is the
NEW socket's, checked against the stored person and space), images, the phone's
location, tool packs, anything of an agent, a ticking timer. A turn that has
any of those is not persisted at all (`eligible`): it is lost like before,
not resumed wrongly.

Rules: chat/API clients only (never voice: a disconnect there is a barge-in,
SPEC §16.8), a TTL of minutes, the claim is one transaction that DELETES the row
(a turn resumes at most once, a second `action_result` finds nothing), an
expired row leaves the restart note in the conversation, the file is 0600 and
`secure_delete`, and it is skipped by the SQLite snapshot (it is a few minutes
of work in flight, not data to keep). Never raises into a turn.
"""
from __future__ import annotations

import json
import logging
import os
import sqlite3
import time
import types
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

log = logging.getLogger("brain-assist.suspended")

FLAG = "ASSIST_SUSPENDED_TURNS"
STORE_FILE = "suspended_turns.sqlite"
# JSON-safe fields of a conversation Binding that a resumed turn needs to record
# itself. NOT: `context_block` (the history's own text), `condensed`, `reloaded`.
BINDING_FIELDS = ("conversation_id", "owner", "channel", "new", "parent_id", "reuse_user_id",
                  "as_root", "channel_key", "read_only", "project_id", "title", "title_source",
                  "meta", "sender", "space_id", "author", "visibility")
# The pending-call keys kept (SPEC §218.5 `idem_key`); `reruns`/`timer_id` calls are not resumable
CALL_FIELDS = ("name", "args", "idem_key")
# The key is the whole scope, not the client's turn id alone: turn ids are not
# globally unique (a voice counter, two people), and a row of one person must
# never be replaced, resumed or deleted by another's.
_SCHEMA = """CREATE TABLE IF NOT EXISTS suspended_turns (
  user_id TEXT NOT NULL, person TEXT NOT NULL, space_id TEXT NOT NULL DEFAULT '',
  conversation_id TEXT NOT NULL, turn_id TEXT NOT NULL, client TEXT NOT NULL,
  call_ids TEXT NOT NULL, record TEXT NOT NULL, created_at REAL NOT NULL,
  expires_at REAL NOT NULL,
  PRIMARY KEY (user_id, person, space_id, conversation_id, turn_id))"""


def enabled() -> bool:
    return os.getenv(FLAG, "0").strip().lower() in ("1", "true", "yes", "on")


def ttl_s() -> float:
    """`SUSPENDED_TURNS_TTL_S` (default 300, 30..1800): minutes, not days."""
    try:
        return max(30.0, min(1800.0, float(os.getenv("SUSPENDED_TURNS_TTL_S", "300"))))
    except ValueError:
        return 300.0


def max_bytes() -> int:
    try:
        return max(10_000, int(os.getenv("SUSPENDED_TURNS_MAX_BYTES", "2000000")))
    except ValueError:
        return 2_000_000


def _store() -> str:
    from . import datadir
    return os.getenv("SUSPENDED_TURNS_STORE") or os.path.join(datadir.data_dir(), STORE_FILE)


def _db() -> sqlite3.Connection:
    path = _store()
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    c = sqlite3.connect(path, timeout=5, isolation_level=None)   # explicit transactions
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA secure_delete=ON")
    c.execute(_SCHEMA)
    return c


def _bump(name: str) -> None:
    from . import lifecycle
    try:
        lifecycle.bump(name)
    except Exception:  # noqa: BLE001
        log.exception("suspended: counter %s", name)


# ── what may be stored ──────────────────────────────────────────────────────
CHANNEL_MARKERS = ("auto_resume", "eval", "long_job")


def eligible(st: Any, sess: Any) -> Optional[str]:
    """None when the suspension may be persisted, else the reason it may not."""
    from .turns import BACKGROUND_CLIENTS
    ctx = st.ctx
    if st.client not in BACKGROUND_CLIENTS:
        return "client"                 # voice: a disconnect is a barge-in, never resumed
    b = st.binding
    if b is None or b.read_only:
        return "no conversation"
    if st.agent is not None:
        return "agent"
    if ctx.packs is not None:
        return "tool packs"
    if st.user_image is not None or ctx.images or ctx.user_image is not None:
        return "image"
    if st.mode or st.ask_answer is not None or ctx.research or ctx.here:
        return "mode"
    if ctx.sources is not None and getattr(ctx.sources, "items", None):
        return "sources"
    if ctx.timers or ctx.artifacts or ctx.confirm is not None or ctx.ask is not None \
            or getattr(ctx, "mail_card", None) is not None \
            or getattr(ctx, "secret_card", None) is not None:
        return "side state"
    if not st.awaiting:
        return "nothing awaited"
    for call in st.awaiting.values():
        if call.get("timer_id") or call.get("reruns") is not None:
            return "location/timer call"
    return None


def to_record(st: Any) -> Dict[str, Any]:
    """The whitelisted, JSON-safe copy of a `TurnState` (explicit fields only)."""
    r = st.route
    b = st.binding
    return {
        "v": 1,
        "turn_id": st.turn_id, "model": st.model, "step": st.step, "client": st.client,
        "messages": st.messages, "tools": st.tools, "user_compact": st.user_compact,
        "reply_quote": getattr(st, "reply_quote", None), "reply_ext": getattr(st, "reply_ext", None),
        "user_index": st.user_index, "input_kind": st.input_kind,
        "awaiting": {cid: {k: c.get(k) for k in CALL_FIELDS if c.get(k) is not None}
                     for cid, c in st.awaiting.items()},
        "results": st.results, "executed": st.executed, "device_keys": st.device_keys,
        "route": {"server_tools": list(r.server_tools), "device_tools": list(r.device_tools),
                  "groups": list(r.groups), "brain_intent": bool(r.brain_intent),
                  "deep": bool(r.deep)} if r is not None else None,
        "binding": {k: getattr(b, k) for k in BINDING_FIELDS},
        "template_kwargs": st.template_kwargs, "sampling": st.sampling,
        "ctx_window": st.ctx_window, "ctx_est": st.ctx_est,
        "attachments_meta": st.attachments_meta, "steps": list(st.steps.steps),
        "timings": {k: v for k, v in st.timings.items() if k not in ("packs",)},
        "idem_scope": st.ctx.idem_scope, "sources_on": st.ctx.sources is not None,
        # SPEC §420 (F4): the markers the approval policy and the tools read; never anything else of the channel
        "channel_markers": {k: True for k in CHANNEL_MARKERS if (getattr(st.ctx, "channel", None) or {}).get(k)},
    }


def _person(p: Any) -> str:
    from . import spaces
    return spaces.person(p)


def _space_id(p: Any) -> str:
    return p.space.id if getattr(p, "space", None) is not None else ""


def scope_of(p: Any) -> tuple:
    """(user_id, person, space id): who a row belongs to."""
    return (p.user_id, _person(p), _space_id(p))


def save(st: Any, sess: Any) -> bool:
    """Called at the moment a turn suspends on phone actions. False = not stored
    (flag off, not eligible, too big, store error): the turn is then as before."""
    if not enabled():
        return False
    try:
        why = eligible(st, sess)
        if why:
            log.info("suspended turn %s not persisted: %s", st.turn_id[:40], why)
            return False
        rec = to_record(st)
        raw = json.dumps(rec, ensure_ascii=False, default=str)
        if len(raw) > max_bytes():
            log.info("suspended turn %s not persisted: %d bytes", st.turn_id[:40], len(raw))
            return False
        if '"image_url"' in raw:
            return False
        p = st.ctx.principal
        now = time.time()
        with _db() as c:
            c.execute("BEGIN IMMEDIATE")
            c.execute("INSERT OR REPLACE INTO suspended_turns (user_id, person, space_id, "
                      "conversation_id, turn_id, client, call_ids, record, created_at, expires_at) "
                      "VALUES (?,?,?,?,?,?,?,?,?,?)",
                      (*scope_of(p), st.binding.conversation_id, st.turn_id,
                       st.client, json.dumps(sorted(st.awaiting)), raw, now, now + ttl_s()))
            c.execute("COMMIT")
        _bump("suspended_saved")
        purge()
        return True
    except Exception:  # noqa: BLE001 — never into a turn
        log.exception("suspended turn not persisted")
        return False


def update_results(st: Any) -> None:
    """Some, not all, of the phone's answers arrived: keep them with the row, so
    the rest can still resume it after a restart."""
    if not enabled():
        return
    try:
        key = (*scope_of(st.ctx.principal), st.binding.conversation_id, st.turn_id)
        with _db() as c:
            row = c.execute("SELECT record FROM suspended_turns WHERE user_id=? AND person=? AND "
                            "space_id=? AND conversation_id=? AND turn_id=?", key).fetchone()
            if row is None:
                return
            rec = json.loads(row["record"])
            rec["results"] = st.results
            rec["executed"] = st.executed
            c.execute("UPDATE suspended_turns SET record=? WHERE user_id=? AND person=? AND "
                      "space_id=? AND conversation_id=? AND turn_id=?",
                      (json.dumps(rec, ensure_ascii=False, default=str), *key))
    except Exception:  # noqa: BLE001
        log.exception("suspended turn: partial results not kept")


def discard(scope: tuple, turn_id: str, conversation_id: Optional[str] = None) -> None:
    """The turn ended, was cancelled or abandoned: no row of THIS person survives
    it (`conversation_id` None = any of their conversations with that turn id)."""
    if not turn_id or not enabled():
        return
    try:
        with _db() as c:
            if conversation_id:
                c.execute("DELETE FROM suspended_turns WHERE user_id=? AND person=? AND space_id=? "
                          "AND conversation_id=? AND turn_id=?", (*scope, conversation_id, turn_id))
            else:
                c.execute("DELETE FROM suspended_turns WHERE user_id=? AND person=? AND space_id=? "
                          "AND turn_id=?", (*scope, turn_id))
    except Exception:  # noqa: BLE001
        log.exception("suspended turn: not discarded")


def discard_conversation(scope: tuple, conversation_id: str) -> None:
    """A new turn starts in this conversation: whatever the person left unanswered
    on the phone is abandoned, as `start_turn` drops `sess.pending` in memory."""
    if not conversation_id or not enabled():
        return
    try:
        with _db() as c:
            c.execute("DELETE FROM suspended_turns WHERE user_id=? AND person=? AND space_id=? "
                      "AND conversation_id=?", (*scope, conversation_id))
    except Exception:  # noqa: BLE001
        log.exception("suspended turns: conversation not cleared")


def has(scope: tuple, conversation_id: str, turn_id: str) -> bool:
    if not enabled() or not turn_id:
        return False
    try:
        with _db() as c:
            return c.execute("SELECT 1 FROM suspended_turns WHERE user_id=? AND person=? AND space_id=? "
                             "AND conversation_id=? AND turn_id=? AND expires_at>?",
                             (*scope, conversation_id or "", turn_id, time.time())).fetchone() is not None
    except Exception:  # noqa: BLE001
        return False


# ── expiry ──────────────────────────────────────────────────────────────────
def _expired_note(rec: Dict[str, Any]) -> None:
    """An expired suspension leaves the restart note in its conversation, so the
    person sees «interrotto dal riavvio, riprova» instead of silence."""
    from . import orchestrator
    from .history import service as history
    try:
        fields = {k: v for k, v in (rec.get("binding") or {}).items() if k in BINDING_FIELDS}
        b = history.Binding(**fields)
        done = sorted(k for k, v in (rec.get("executed") or {}).items() if v)
        note = (f"{orchestrator.RESTART_NOTE} Eseguite prima dell'interruzione: {', '.join(done)}."
                if done else orchestrator.RESTART_NOTE)
        sess = types.SimpleNamespace(conversation_id=None, conversation_new=False, device_tools={},
                                     history=[])
        from . import reply_quote
        history.record_interrupted(b, sess, reply_quote.stored_text(rec.get("user_compact") or "", rec.get("reply_ext")),
                                   rec.get("input_kind") or "text",
                                   note, turn_id=rec.get("turn_id") or "",
                                   attachments=rec.get("attachments_meta") or None,
                                   reply_to=reply_quote.snapshot(rec.get("reply_quote")) or reply_quote.snapshot(rec.get("reply_ext")))
    except Exception:  # noqa: BLE001
        log.exception("suspended turn: expiry note not written")


def purge(now: Optional[float] = None) -> int:
    """Delete the expired rows (writing each one's note). At startup, on every
    save and on a claim. Returns how many."""
    now = now if now is not None else time.time()
    out = 0
    try:
        with _db() as c:
            c.execute("BEGIN IMMEDIATE")
            rows = c.execute("SELECT record FROM suspended_turns WHERE expires_at<=?",
                             (now,)).fetchall()
            c.execute("DELETE FROM suspended_turns WHERE expires_at<=?", (now,))
            c.execute("COMMIT")
    except Exception:  # noqa: BLE001
        log.exception("suspended turns: purge")
        return 0
    for r in rows:
        try:
            _expired_note(json.loads(r["record"]))
        except ValueError:
            pass
        _bump("suspended_expired")
        out += 1
    if out:
        log.warning("suspended turns: %d expired, their conversations got the restart note", out)
    return out


# ── claim ───────────────────────────────────────────────────────────────────
@dataclass
class Claim:
    record: Dict[str, Any]
    turn_id: str
    conversation_id: str


def claim(p: Any, call_id: str, conversation_id: Optional[str] = None) -> Optional[Claim]:
    """The row an `action_result` for `call_id` belongs to, for THIS person and
    space (re-checked on the new socket's principal), claimed atomically: the
    row is deleted in the same transaction, so a second claim finds nothing."""
    if not enabled() or not call_id:
        return None
    try:
        purge()
        now = time.time()
        with _db() as c:
            c.execute("BEGIN IMMEDIATE")
            rows = c.execute("SELECT turn_id, conversation_id, call_ids, record FROM suspended_turns "
                             "WHERE user_id=? AND person=? AND space_id=? AND expires_at>? "
                             "ORDER BY created_at DESC", (*scope_of(p), now)).fetchall()
            hit = None
            for r in rows:
                if conversation_id and r["conversation_id"] != conversation_id:
                    continue
                try:
                    if call_id in json.loads(r["call_ids"]):
                        hit = r
                        break
                except ValueError:
                    continue
            if hit is None:
                c.execute("COMMIT")
                return None
            c.execute("DELETE FROM suspended_turns WHERE user_id=? AND person=? AND space_id=? "
                      "AND conversation_id=? AND turn_id=?",
                      (*scope_of(p), hit["conversation_id"], hit["turn_id"]))
            c.execute("COMMIT")
        return Claim(json.loads(hit["record"]), hit["turn_id"], hit["conversation_id"])
    except Exception:  # noqa: BLE001
        log.exception("suspended turn: claim failed")
        return None


# ── rebuild ─────────────────────────────────────────────────────────────────
def rebuild(rec: Dict[str, Any], p: Any, sess: Any, emit: Any) -> Any:
    """A `TurnState` from a stored record, bound to the NEW socket's principal and
    session. What was never stored is rebuilt the way `start_turn` builds it."""
    from . import orchestrator as o
    from . import sources, steps
    from .history import service as history
    from .mcp_client import tools_for
    from .router import Route
    from .tools import ToolContext
    b = history.Binding(**{k: v for k, v in (rec.get("binding") or {}).items() if k in BINDING_FIELDS})
    rt = rec.get("route") or {}
    route = Route(server_tools=list(rt.get("server_tools") or []), device_tools=list(rt.get("device_tools") or []),
                  groups=list(rt.get("groups") or []), brain_intent=bool(rt.get("brain_intent")),
                  deep=bool(rt.get("deep")))
    turn_id = rec["turn_id"]
    ctx = ToolContext(principal=p, session=sess, user_text=rec.get("user_compact") or "", turn_id=turn_id,
                      channel={k: True for k in CHANNEL_MARKERS if (rec.get("channel_markers") or {}).get(k)},
                      extra_tools={t.name: t for t in tools_for(p, None)},
                      idem_scope=rec.get("idem_scope") or "")
    ctx.model = rec.get("model") or ""        # SPEC 73.9: the resumed turn keeps its model, and the tool block with it
    ctx.conversation = {"id": b.conversation_id, "owner": b.owner}
    ctx.emit = emit
    if rec.get("sources_on"):
        ctx.sources = sources.TurnSources()
    timings = dict(rec.get("timings") or {})
    timings.setdefault("llm", [])
    timings.setdefault("tools", [])
    timings["restored"] = True
    log_steps = steps.StepLog(turn_id=turn_id, emit=emit, steps=list(rec.get("steps") or []))
    ctx.steps = log_steps
    st = o.TurnState(
        messages=rec["messages"], tools=rec.get("tools") or [], model=rec["model"], route=route,
        ctx=ctx, t0=time.perf_counter(), turn_id=turn_id, step=int(rec.get("step") or 0),
        awaiting={k: dict(v) for k, v in (rec.get("awaiting") or {}).items()},
        results=dict(rec.get("results") or {}), executed=dict(rec.get("executed") or {}),
        client=rec.get("client") or "chat", user_compact=rec.get("user_compact") or "",
        reply_quote=rec.get("reply_quote"), reply_ext=rec.get("reply_ext"),
        user_index=int(rec.get("user_index") or 0), paused_at=time.perf_counter(), timings=timings,
        binding=b, input_kind=rec.get("input_kind") or "text",
        attachments_meta=list(rec.get("attachments_meta") or []),
        template_kwargs=rec.get("template_kwargs"), sampling=rec.get("sampling") or "",
        steps=log_steps, ctx_window=int(rec.get("ctx_window") or 0), ctx_est=int(rec.get("ctx_est") or 0),
        device_keys=dict(rec.get("device_keys") or {}))
    ctx.messages = st.messages
    ctx.may_call = lambda n: o._callable(st, n) and o._agent_ok(st, n, sess)
    return st


def reset_for_tests() -> None:
    """Tests only."""
    try:
        with _db() as c:
            c.execute("DELETE FROM suspended_turns")
    except Exception:  # noqa: BLE001
        pass
