# SPDX-License-Identifier: AGPL-3.0-only
"""Live Brain View: the in-process event bus (SPEC §221).

What it is. A tiny publish/subscribe in memory that lets the owner's dashboard
watch, while ERI answers, WHICH parts of the brain the turn touches: the route,
the memory fast-lane hits, the tool packs, the tool calls, the sub-agents, the
prompt-cache numbers and the voice state. It is a view of facts the orchestrator
already knows; it changes nothing about the turn.

Hard rules (each one has a test, `tests/test_livebus.py`):

* **Zero cost when nobody watches.** Every hook starts with one dict lookup
  (`_SUBS`); the projection, the clock and the queues are touched only after it.
  With the feature off (`BRAIN_LIVE` unset) nobody can subscribe, so the lookup
  is on an empty dict.
* **Never in the way of the turn.** `publish` is synchronous and uses
  `put_nowait` on bounded queues; a slow tab loses its OLDEST events (and is told
  with a `gap` event), it never slows the answer. Nothing here is awaited on the
  turn path and nothing here raises into it.
* **Nothing but ids and short labels.** Every event is built from a per-kind
  whitelist of fields, and every string is checked against a strict identifier
  pattern: no prompt, no answer, no reasoning, no tool arguments or results, no
  memory text, no entity names. The stream is safe to log by accident.
* **Owner only.** Events are published under the PERSON of the turn
  (`spaces.person`, the same rule as `turns.watching()`); a subscriber receives
  only its own person's events, so another member of a work space sees nothing.
  A work-space turn never publishes memory hits.
* **No persistence.** No disk, no log line with an event body (only counts).

One process: the container runs `uvicorn --workers 1`. In-memory fan-out is only
valid while that holds, so `enabled()` refuses to switch on with more workers.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import time
from collections import OrderedDict
from typing import Any, Callable, Dict, Iterable, List, Optional

log = logging.getLogger("brain.live")

SCHEMA_VERSION = 1
MAX_QUEUE = 256               # events per subscriber before the oldest is dropped
MAX_SUBS_PER_PERSON = 4
MAX_ITEMS = 12                # memory hits per `mem.hit`
HEARTBEAT_S = 15.0
_MAX_TURNS = 64               # per-turn clocks kept (oldest forgotten)

# person -> subscribers. Empty almost always: the whole cost of the feature when
# nobody watches is `_SUBS.get(person)`.
_SUBS: Dict[str, "set[Subscriber]"] = {}
# turn id -> {t0, seen (step id + phase), voice}. Only filled while someone watches.
_TURNS: "OrderedDict[str, Dict[str, Any]]" = OrderedDict()
# person -> last voice state, so a repeated state is not re-published
_VOICE: Dict[str, str] = {}

_warned_workers = False


def enabled() -> bool:
    """The feature switch: `BRAIN_LIVE=on` (default off) and a single worker."""
    global _warned_workers
    if os.getenv("BRAIN_LIVE", "").strip().lower() not in ("1", "on", "true", "yes"):
        return False
    try:
        workers = int(os.getenv("WEB_CONCURRENCY", "1") or 1)
    except ValueError:
        workers = 1
    if workers > 1:
        if not _warned_workers:
            _warned_workers = True
            log.error("BRAIN_LIVE needs a single worker (WEB_CONCURRENCY=%d): feature kept off", workers)
        return False
    return True


# ── validators: the only way a value gets into an event ─────────────────────
_IDENT = re.compile(r"^[A-Za-z0-9_.:\-]{1,64}$")
_TOOL = re.compile(r"^[a-z][a-z0-9_.:\-]{0,39}$")          # registry-style tool and pack names
_LABEL = re.compile(r"^[A-Za-z0-9_.:\- ]{1,32}$")
_UUID = re.compile(r"^[0-9A-Fa-f\-]{8,40}$")


def _ident(v: Any) -> Optional[str]:
    return v if isinstance(v, str) and _IDENT.match(v) else None


def _cid(v: Any) -> Optional[str]:
    return v if isinstance(v, str) and re.match(r"^c\d{1,6}$", v) else None


def _tool(v: Any) -> Optional[str]:
    return v if isinstance(v, str) and _TOOL.match(v) else None


def _label(v: Any) -> Optional[str]:
    return v if isinstance(v, str) and _LABEL.match(v) else None


def _mid(v: Any) -> Optional[str]:
    return v if isinstance(v, str) and _UUID.match(v) else None


def _int(lo: int, hi: int) -> Callable[[Any], Optional[int]]:
    def f(v: Any) -> Optional[int]:
        if isinstance(v, bool) or not isinstance(v, (int, float)) or v != v:
            return None
        return max(lo, min(hi, int(v)))
    return f


def _unit(v: Any) -> Optional[float]:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or v != v:
        return None
    return round(max(0.0, min(1.0, float(v))), 3)


def _bool(v: Any) -> Optional[bool]:
    return v if isinstance(v, bool) else None


def _enum(*allowed: str) -> Callable[[Any], Optional[str]]:
    ok = frozenset(allowed)
    return lambda v: v if isinstance(v, str) and v in ok else None


def _list(item: Callable[[Any], Any], n: int) -> Callable[[Any], Optional[list]]:
    def f(v: Any) -> Optional[list]:
        if not isinstance(v, (list, tuple)):
            return None
        out = [x for x in (item(i) for i in list(v)[:n]) if x is not None]
        return out
    return f


def _mem_item(v: Any) -> Optional[dict]:
    if not isinstance(v, dict):
        return None
    m, s, u = _mid(v.get("m")), _unit(v.get("s")), _enum("own", "family", "other")(v.get("u"))
    if m is None:
        return None
    out: Dict[str, Any] = {"m": m}
    if s is not None:
        out["s"] = s
    if u is not None:
        out["u"] = u
    return out


_MS = _int(0, 3_600_000)
_TOK = _int(0, 10_000_000)
_COUNT = _int(0, 100_000)

# kind -> field -> validator. Anything else is dropped, whatever the caller passed.
SCHEMA: Dict[str, Dict[str, Callable[[Any], Any]]] = {
    "turn.start": {"surface": _enum("chat", "pill", "car", "voice", "api"),
                   "space": _enum("personal", "work")},
    "voice": {"state": _enum("idle", "listening", "thinking", "speaking", "error")},
    "route": {"packs": _list(_tool, 16), "profile": _enum("chat", "pill"), "agent": _label,
              "lane": _enum("local", "api"), "model_label": _label},
    "pack": {"id": _tool, "on": _bool, "by": _enum("router", "model"), "tools_tokens": _TOK},
    "mem.hit": {"lane": _enum("fast", "ask"), "n": _COUNT, "items": _list(_mem_item, MAX_ITEMS),
                "elsewhere": _COUNT},
    "tool": {"id": _cid, "name": _tool, "phase": _enum("start", "end"), "ok": _bool, "ms": _MS,
             "results": _COUNT},
    "agent": {"id": _cid, "name": _label, "phase": _enum("start", "end"), "sub_tools": _COUNT},
    "cache": {"step": _COUNT, "prompt_tokens": _TOK, "cached_tokens": _TOK, "prefix_stable": _bool,
              "ttft_ms": _MS},
    "turn.end": {"ms": _MS, "steps": _COUNT, "status": _enum("ok", "error", "cancelled")},
    "gap": {"lost": _COUNT},
}


def project(kind: str, fields: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The event body for `kind`: only whitelisted fields, each validated."""
    spec = SCHEMA.get(kind)
    if spec is None:
        return None
    out: Dict[str, Any] = {"k": kind}
    for name, check in spec.items():
        if name in fields:
            v = check(fields[name])
            if v is not None:
                out[name] = v
    return out


def _turn_key(turn: Any) -> str:
    """The turn id as the stream shows it: an opaque hash (the client chooses the
    real id, and nothing it chose goes out)."""
    return "t" + hashlib.sha1(str(turn or "").encode("utf-8", "replace")).hexdigest()[:10]


# ── subscribers ─────────────────────────────────────────────────────────────
class Subscriber:
    """One open SSE stream of one person: a bounded queue that drops its oldest."""

    def __init__(self, person: str):
        self.person = person
        self.q: "asyncio.Queue[dict]" = asyncio.Queue(MAX_QUEUE)
        self.lost = 0
        self.seq = 0
        self._held: Optional[dict] = None

    def push(self, ev: dict) -> None:
        """Never blocks, never raises: on overflow the OLDEST event goes."""
        try:
            self.q.put_nowait(ev)
            return
        except asyncio.QueueFull:
            pass
        try:
            self.q.get_nowait()
        except asyncio.QueueEmpty:
            pass
        self.lost += 1
        try:
            self.q.put_nowait(ev)
        except asyncio.QueueFull:
            self.lost += 1

    def _stamp(self, ev: dict) -> dict:
        self.seq += 1
        return {"v": SCHEMA_VERSION, "seq": self.seq, **ev}

    async def next(self, timeout: float) -> Optional[dict]:
        """The next event (`seq` is per subscriber), a `gap` first after an
        overflow; None after `timeout` s of silence (the caller sends a heartbeat)."""
        if self._held is not None:
            ev, self._held = self._held, None
            return self._stamp(ev)
        try:
            ev = await asyncio.wait_for(self.q.get(), timeout)
        except asyncio.TimeoutError:
            return None
        if self.lost:
            lost, self.lost = self.lost, 0
            self._held = ev
            return self._stamp({"k": "gap", "t": ev.get("t", 0), "turn": ev.get("turn", ""),
                                "lost": min(lost, 100_000)})
        return self._stamp(ev)


class TooMany(Exception):
    pass


def at_capacity(person: str) -> bool:
    return len(_SUBS.get(person) or ()) >= MAX_SUBS_PER_PERSON


def subscribe(person: str) -> Subscriber:
    subs = _SUBS.setdefault(person, set())
    if len(subs) >= MAX_SUBS_PER_PERSON:
        if not subs:
            _SUBS.pop(person, None)
        raise TooMany()
    s = Subscriber(person)
    subs.add(s)
    return s


def unsubscribe(sub: Subscriber) -> None:
    subs = _SUBS.get(sub.person)
    if subs is None:
        return
    subs.discard(sub)
    if not subs:
        _SUBS.pop(sub.person, None)
        _VOICE.pop(sub.person, None)
        _LAST_PREFIX.pop(sub.person, None)
        if not _SUBS:
            _TURNS.clear()


def watched(person: str) -> bool:
    return bool(_SUBS) and bool(_SUBS.get(person))


def subscriber_count() -> int:
    return sum(len(s) for s in _SUBS.values())


# ── publishing ──────────────────────────────────────────────────────────────
def _turn_state(turn: str) -> Dict[str, Any]:
    st = _TURNS.get(turn)
    if st is None:
        st = _TURNS[turn] = {"t0": time.monotonic(), "seen": set(), "ids": {}}
        while len(_TURNS) > _MAX_TURNS:
            _TURNS.popitem(last=False)
    return st


def publish(person: str, turn: Any, kind: str, **fields: Any) -> None:
    """Publish one event of `person`'s turn. Synchronous, never raises."""
    subs = _SUBS.get(person) if _SUBS else None
    if not subs:
        return                              # nobody watching: this lookup is all it costs
    try:
        ev = project(kind, fields)
        if ev is None:
            return
        key = _turn_key(turn)
        ev["t"] = round((time.monotonic() - _turn_state(key)["t0"]) * 1000)
        ev["turn"] = key
        for s in tuple(subs):
            s.push(ev)
    except Exception:  # noqa: BLE001 - the live view never touches the turn
        log.debug("publish failed", exc_info=True)


def _person_of(p: Any) -> str:
    from . import spaces
    return spaces.person(p) if p is not None else ""


def _is_work(p: Any) -> bool:
    return getattr(p, "space", None) is not None


# ── hooks (called from the places that already know the facts) ──────────────
def on_emit(run: Any, obj: Dict[str, Any]) -> None:
    """Called first in `TurnRun.emit`: feeds `turn.start`, `tool`, `agent` and
    `voice` from the messages the turn already sends to its client."""
    if not _SUBS:
        return
    subs = _SUBS.get(run.person)
    if not subs:
        return
    try:
        _on_emit(run, obj)
    except Exception:  # noqa: BLE001
        log.debug("on_emit failed", exc_info=True)


_SURFACE = {"chat": "chat", "api": "api"}


def _on_emit(run: Any, obj: Dict[str, Any]) -> None:
    person, turn = run.person, run.turn_id
    st = _turn_state(_turn_key(turn))
    if "started" not in st:
        st["started"] = True
        publish(person, turn, "turn.start", surface=_SURFACE.get(run.client, "voice"),
                space="work" if run.space else "personal")
    typ = obj.get("type")
    if typ == "step":
        step = obj.get("step") or {}
        if step.get("kind") != "tool":
            return
        # the id the model/tool layer made up is never forwarded: a per-turn counter
        sid, status = st["ids"].setdefault(str(step.get("id") or ""), "c%d" % (len(st["ids"]) + 1)), step.get("status")
        if step.get("name") == "consult_agent":
            _agent(person, turn, st, sid, status, step)
            return
        if status == "running":
            if (sid, "start") not in st["seen"]:
                st["seen"].add((sid, "start"))
                publish(person, turn, "tool", id=sid, name=step.get("name"), phase="start")
        elif status in ("ok", "error") and (sid, "end") not in st["seen"]:
            st["seen"].add((sid, "end"))
            publish(person, turn, "tool", id=sid, name=step.get("name"), phase="end",
                    ok=status == "ok", ms=step.get("ms"), results=step.get("results"))
    elif typ == "transcript" and obj.get("final"):
        _voice(person, turn, "thinking")
    elif typ == "audio_start":
        _voice(person, turn, "speaking")
    elif typ in ("audio_end", "done"):
        _voice(person, turn, "idle")
    elif typ == "error":
        _voice(person, turn, "error")


def _agent(person: str, turn: str, st: Dict[str, Any], sid: str, status: Any, step: Dict[str, Any]) -> None:
    subs_n = len(step.get("sub") or [])
    if status == "running":
        if (sid, "start") not in st["seen"]:
            st["seen"].add((sid, "start"))
            publish(person, turn, "agent", id=sid, name=step.get("agent"), phase="start", sub_tools=subs_n)
    elif status in ("ok", "error") and (sid, "end") not in st["seen"]:
        st["seen"].add((sid, "end"))
        publish(person, turn, "agent", id=sid, name=step.get("agent"), phase="end", sub_tools=subs_n)


def _voice(person: str, turn: str, state: str) -> None:
    if _VOICE.get(person) == state:
        return
    _VOICE[person] = state
    publish(person, turn, "voice", state=state)


def voice_listening(p: Any, turn_id: Any) -> None:
    """The phone started sending audio (`ws.Conn.start_partials`)."""
    if not _SUBS:
        return
    try:
        person = _person_of(p)
        if _SUBS.get(person):
            _voice(person, turn_id, "listening")
    except Exception:  # noqa: BLE001
        log.debug("voice hook failed", exc_info=True)


def turn_end(run: Any, status: str, error: Optional[str] = None) -> None:
    """`turns.finish`: the turn is over (answer recorded, failed or cancelled)."""
    if not _SUBS:
        return
    try:
        person, turn = run.person, run.turn_id
        if not _SUBS.get(person):
            return
        st = _TURNS.get(_turn_key(turn))
        if st is None:
            return                              # watched only after it ended
        end = ("cancelled" if error == "cancelled" else "error" if status == "error" else "ok")
        steps = sum(1 for x in st["seen"] if x[1] == "end")
        publish(person, turn, "turn.end", ms=round((time.time() - run.started_at) * 1000), steps=steps,
                status=end)
        _TURNS.pop(_turn_key(turn), None)
        if end != "ok":
            _VOICE[person] = "idle"
    except Exception:  # noqa: BLE001
        log.debug("turn_end failed", exc_info=True)


# Orchestrator hooks: they take the tool context (`ctx.principal`, `ctx.turn_id`).
def _ctx(ctx: Any) -> Optional[tuple]:
    if not _SUBS:
        return None
    p = getattr(ctx, "principal", None)
    person = _person_of(p)
    if not person or not _SUBS.get(person):
        return None
    return person, getattr(ctx, "turn_id", ""), p


def route(ctx: Any, loaded: Dict[str, str], profile: str, agent: Optional[str], model: str,
          tools_tokens: Optional[int] = None) -> None:
    """The router's decision of the turn: the packs it preloaded (one `pack` event
    each), the profile, the agent and the lane (local model or a paid API one)."""
    c = _ctx(ctx)
    if c is None:
        return
    lane = "local"
    try:
        from . import model_registry
        lane = "api" if model_registry.is_paid(model) else "local"
    except Exception:  # noqa: BLE001
        pass
    publish(c[0], c[1], "route", packs=list(loaded), profile=profile, agent=agent or None, lane=lane,
            model_label=model if lane == "local" else "api-model")
    for pid in loaded:
        publish(c[0], c[1], "pack", id=pid, on=True, by="router", tools_tokens=tools_tokens)


def pack(ctx: Any, pid: str, on: bool, by: str, tools_tokens: Optional[int] = None) -> None:
    c = _ctx(ctx)
    if c is not None:
        publish(c[0], c[1], "pack", id=pid, on=on, by=by, tools_tokens=tools_tokens)


def mem_hit(ctx: Any, mems: Iterable[Dict[str, Any]], lane: str = "fast") -> None:
    """Memory ids and scores ONLY. A work-space turn publishes nothing here."""
    c = _ctx(ctx)
    if c is None:
        return
    person, turn, p = c
    if _is_work(p):
        return
    me = getattr(p, "user_id", "")
    kinds = {}
    try:
        from . import brain
        kinds = {u: d.get("kind", "human") for u, d in (brain._REG.get("users") or {}).items()}
    except Exception:  # noqa: BLE001
        pass
    items: List[Dict[str, Any]] = []
    elsewhere = 0
    ml = list(mems)
    for m in ml:
        u = m.get("_user") or ""
        who = "own" if u == me else ("family" if kinds.get(u, "human") != "human" else "other")
        if who == "other":
            elsewhere += 1                    # a memory of someone else: only a number
            continue
        if len(items) < MAX_ITEMS:
            items.append({"m": m.get("id"), "s": m.get("score"), "u": who})
    publish(person, turn, "mem.hit", lane=lane, n=len(ml), items=items, elsewhere=elsewhere)


_PREFIX = re.compile(r"(tools:\w+ sys:\w+)")
_LAST_PREFIX: Dict[str, str] = {}


def cache(ctx: Any, entry: Dict[str, Any], shape: Any = None) -> None:
    """Per LLM step: the numbers the orchestrator already computed. `cached_tokens`
    stays absent when the backend does not report it (the client shows «n/d»).
    `prefix_stable`: the tools and system parts of the prompt, the model and the
    chat-template kwargs (`reasoning_effort` is rendered BEFORE the tools block
    and is the known cache invalidator: it is not in `prefix_fp`) equal the
    previous step's; None when there is no previous one."""
    c = _ctx(ctx)
    if c is None:
        return
    m = _PREFIX.search(str(entry.get("prefix_fp") or ""))
    stable = None
    if m is not None:
        key = m.group(1) + " " + json.dumps(shape, sort_keys=True, default=str)
        prev = _LAST_PREFIX.get(c[0])
        stable = None if prev is None else prev == key
        _LAST_PREFIX[c[0]] = key
    publish(c[0], c[1], "cache", step=entry.get("step"), prompt_tokens=entry.get("prompt_tokens"),
            cached_tokens=entry.get("cached_tokens"), prefix_stable=stable,
            ttft_ms=entry.get("first_token_ms"))


def late_join(person: str) -> List[Dict[str, Any]]:
    """Events a subscriber gets on connect, for a turn already running: its
    `turn.start` and the tool calls still in flight (from the steps the turn
    keeps for `attach`). Pack and cache state are NOT reconstructed: they are
    not kept when nobody watches."""
    from . import turns
    out: List[Dict[str, Any]] = []
    for run in list(turns._RUNS.values()):
        if run.finished or run.person != person:
            continue
        turn = _turn_key(run.turn_id)
        ev = project("turn.start", {"surface": _SURFACE.get(run.client, "voice"),
                                    "space": "work" if run.space else "personal"})
        if ev is not None:
            out.append({**ev, "t": 0, "turn": turn})
        for e in run.events:
            step = e.get("step") or {}
            if e.get("type") == "step" and step.get("kind") == "tool" and step.get("status") == "running":
                name = "agent" if step.get("name") == "consult_agent" else "tool"
                body = (project("agent", {"id": step.get("id"), "name": step.get("agent"), "phase": "start"})
                        if name == "agent" else
                        project("tool", {"id": step.get("id"), "name": step.get("name"), "phase": "start"}))
                if body is not None:
                    out.append({**body, "t": 0, "turn": turn})
    return out
