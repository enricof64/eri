# SPDX-License-Identifier: AGPL-3.0-only
"""The funnel source `agent_event` (SPEC §426): triggers go THROUGH the event funnel of §226, not around it.

What it reuses, and what it adds on top because the funnel's own stages are written for mail, documents and infra:

* the inbox (`store.ingest`): coalescing of the same event while it waits, a cooldown after it was handled, the §226
  audit columns, 30 days of history, and SHADOW rows (`shadow=1`: classified and counted, never acted on, left out of
  the day's digest and stats);
* the person's quiet hours (`prefs.quiet_start` / `quiet_end`): a due event waits until they end;
* a per-person hourly and daily budget of its OWN (`AGENT_TRIGGERS_PER_HOUR` 12, `AGENT_TRIGGERS_PER_DAY` 60), because
  the funnel's model-call budget (§164: 4/hour, 12/day for mail triage) must not be spent by a trigger, nor the other
  way round; the run itself is bounded by the agent's own caps (§425);
* a storm guard: the 429s of a flooded hook leave ONE audit row per hook and hour (a flood is a counter, not a
  row per request).

An event with an `agent_id` (here: always) is NOT given to the owner's stage 2: `engine.stage2` walks only infra, mail
and documents, so these rows are dispatched here, into a run of that agent's hidden schedule (`kind = 'trigger'`),
executed by the existing scheduler (`run_pending`) exactly like a «Run now». Quiet-hours and cap deferrals are re-tried
by `triggers.pump`.

The event row keeps ONLY the fields the hook selected, clipped (never the whole payload); shadow rows keep none.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import time
import uuid
from typing import Any, Dict, List, Optional, Tuple

log = logging.getLogger("brain-assist.proactive.agent_events")

SOURCE = "agent_event"
COOLDOWN_S = 30
STORM_WINDOW_S = 3600
LEVELS_OK = ("read", "inbox", "propose")  # `act` behaves as `propose` (autonomy.effective); `off` never runs; a trigger run has no job class, so `inbox` runs as `read` (SPEC §880)


def _num(name: str, default: int) -> int:
    try:
        return max(1, int(os.getenv(name, default)))
    except ValueError:
        return default


def per_hour() -> int:
    return _num("AGENT_TRIGGERS_PER_HOUR", 12)


def per_day() -> int:
    return _num("AGENT_TRIGGERS_PER_DAY", 60)


def _h(s: str) -> str:
    return hashlib.sha1(s.encode("utf-8", "replace")).hexdigest()


def _agent(aid: str) -> Optional[Dict[str, Any]]:
    from ..agents import service as svc
    a = svc.store().get(aid)
    return None if a is None or a.get("archived") else a


def level_of(agent: Dict[str, Any]) -> str:
    from ..agents import autonomy
    return autonomy.effective(agent.get("meta"))


def _count(owner: str, since: float, *, shadow: bool, status: Optional[str] = None) -> int:
    from . import store
    sql = "SELECT COUNT(*) AS n FROM events WHERE user_id=? AND source=? AND shadow=? AND created>=?"
    args: tuple = (owner, SOURCE, 1 if shadow else 0, since)
    if status:
        sql += " AND status=?"
        args += (status,)
    r = store._rows(sql, args)
    return int(r[0]["n"]) if r else 0


def _day_start(now: float) -> float:
    from . import engine
    return engine.day_start(now)


# ── a flooded hook ──────────────────────────────────────────────────────────

def note_rate_limited(hook: Dict[str, Any], now: float) -> None:
    """The storm guard's record of a flooded hook: one audit row per hook and hour, no payload, no row per request."""
    from . import store
    owner, name = hook["owner"], f"hook_storm:{hook['id']}"
    last = store.cursor(owner, name)
    if last is not None and now - float(last) < STORM_WINDOW_S:
        return
    store.set_cursor(owner, name, str(now))
    store.ingest(owner, SOURCE, f"storm:{hook['id']}", "(rate limit)", "", status="dropped",
                 rule="limite di frequenza del trigger", severity="warning", data={}, now=now, verdict="drop",
                 sender_class="agent_hook", why={"s0": "drop", "sc": "agent_hook", "storm": "first"})


# ── one trigger firing ──────────────────────────────────────────────────────

def fire(hook: Dict[str, Any], fields: Dict[str, str], now: float, *, dedupe: str = "") -> Dict[str, Any]:
    """A verified trigger arrived (webhook, event or an accepted mail). Never runs the model itself: in `shadow` it
    records, in `on` it ingests the event and queues a run of the agent. Returns the API's answer body, with the
    HTTP status under `http`."""
    from ..agents import triggers
    from . import store
    owner, kind = hook["owner"], hook["kind"]
    agent = _agent(hook["agent_id"])
    if agent is None:
        return {"status": "refused", "reason": "agent_gone", "http": 404}
    triggers.touch(hook["id"], now)
    level = level_of(agent)
    can_run = level in LEVELS_OK
    m = triggers.mode()
    if m == "shadow":
        if _count(owner, _day_start(now), shadow=True) >= per_day():
            return {"status": "shadow", "recorded": False, "http": 202}
        store.ensure_cursor(owner, "shadow_since:" + SOURCE, str(now))
        rule = (f"trigger {kind}: avrebbe eseguito ({level})" if can_run
                else f"trigger {kind}: non eseguibile, autonomia {level}")
        store.ingest(owner, SOURCE, "shadow:" + _h(hook["id"] + ":" + (dedupe or str(now)))[:20], "(shadow)", "",
                     status="shadow", rule=rule, severity="info", data={}, now=now, verdict="batch",
                     sender_class="agent_hook", why={"s0": "triage", "sc": "agent_hook"}, shadow=True)
        _shadow_line(hook, agent, now)
        return {"status": "shadow", "recorded": True, "would_run": can_run, "http": 202}
    if not can_run:
        return {"status": "refused", "reason": "autonomy_off",
                "message": "the agent's autonomy is off: a trigger never wakes an agent that may not work alone",
                "http": 409}
    if _count(owner, _day_start(now), shadow=False, status="done") >= per_day():
        return {"status": "refused", "reason": "daily_cap", "http": 429}
    mail = kind == "mail" and bool(dedupe)
    key = f"{hook['id']}:{_h(dedupe if mail else json.dumps(fields, sort_keys=True, ensure_ascii=False))[:16]}"
    if mail and store.latest_by_key(owner, SOURCE, key) is not None:
        return {"status": "coalesced", "http": 200}          # the same message (Message-ID) never runs twice
    ev, how = store.ingest(owner, SOURCE, key, (hook.get("name") or kind)[:80], "", status="queued",
                           rule=f"trigger {kind}", severity="info",
                           data={"hook": hook["id"], "kind": kind, "fields": fields}, due=now,
                           cooldown_s=COOLDOWN_S, now=now, verdict="batch", sender_class="agent_hook",
                           why={"s0": "triage", "sc": "agent_hook"})
    if how in ("coalesced", "handled"):
        return {"status": "coalesced", "http": 200}
    rid, why = dispatch(ev, hook, agent, now)
    if rid:
        return {"status": "queued", "run": rid, "http": 202}
    return {"status": "queued", "deferred": why, "http": 202}


def _shadow_line(hook: Dict[str, Any], agent: Dict[str, Any], now: float) -> None:
    """ONE line in the agent's own conversation per hook and hour: the hook and its kind, never payload text."""
    from . import store
    owner, name = hook["owner"], f"shadow_line:{hook['id']}"
    last = store.cursor(owner, name)
    if last is not None and now - float(last) < 3600:
        return
    store.set_cursor(owner, name, str(now))
    try:
        from ..agents import triggers
        from ..history import service as history
        from ..schedules import runner
        spec = runner.AgentSpec(id=agent["id"], name=agent.get("name") or "")
        cid = runner.ensure_agent_conversation({"owner": owner}, spec)
        st = history.store()
        conv = st.get_conversation(cid) or {}
        st.add_message(cid, "assistant", triggers.t("shadow_line", kind=hook["kind"], hook=hook.get("name") or hook["id"]),
                       conv.get("current_leaf_id"), channel="schedule",
                       meta={"kind": "trigger_shadow", "hook_id": hook["id"]})
    except Exception:  # noqa: BLE001 - a missing line never loses the recorded event
        log.exception("trigger shadow line")


# ── dispatching a queued event into a run ───────────────────────────────────

def _schedule_for(hook: Dict[str, Any], agent: Dict[str, Any]) -> Dict[str, Any]:
    """The hidden schedule one hook's runs belong to: `kind = 'trigger'` (no list shows it), no `next_run` (the
    scheduler never ticks it), the owner's principal. The run machinery needs a schedule row; nothing else does."""
    from ..agents import triggers
    from ..auth import Principal
    from ..schedules import runner, store as sstore
    sid = hook.get("trigger_schedule")
    sch = sstore.get(sid) if sid else None
    if sch is not None:
        return sch
    sch = sstore.insert({"owner": hook["owner"], "name": ("Trigger: " + (hook.get("name") or hook["id"]))[:80],
                         "prompt": triggers.t("task", kind=hook["kind"]), "spec": {}, "cron": "0 0 1 1 *",
                         "agent_id": agent["id"], "notify": "always", "max_runtime_s": 300, "enabled": False,
                         "next_run": None, "principal": {}, "kind": "trigger", "trigger": hook["kind"]})
    p = Principal(user_id=hook["owner"], scopes=(hook["owner"],), token_name="trigger",
                  declared_scope=hook["owner"], unrestricted=False, display_name=hook["owner"])
    sstore.update(sch["id"], {"principal": runner.principal_snapshot(p, sch["id"])}, touch=False)
    triggers._write("UPDATE agent_hooks SET trigger_schedule=? WHERE id=?", (sch["id"], hook["id"]))
    return sstore.get(sch["id"]) or sch


def dispatch(ev: Dict[str, Any], hook: Dict[str, Any], agent: Dict[str, Any], now: float) -> Tuple[Optional[str], str]:
    """Turn ONE queued event into a queued run, or say why not now. Returns `(run id, "")` or `(None, reason)`.
    Reasons `quiet` and `cap_hour` leave the event queued (later `due`); the others close it."""
    from ..schedules import runner, store as sstore
    from . import engine, prefs as prefs_mod, rules, store
    owner = hook["owner"]
    if not hook.get("enabled"):
        store.finish(ev["id"], "dropped", "trigger spento", rule="trigger spento", now=now)
        return None, "disabled"
    if level_of(agent) not in LEVELS_OK:
        store.finish(ev["id"], "dropped", "autonomia spenta", rule="autonomia spenta", now=now)
        return None, "autonomy_off"
    p = prefs_mod.get(owner)
    local = engine._local(now)
    if rules.in_quiet(local, p["quiet_start"], p["quiet_end"]):
        end = rules.quiet_end(local, p["quiet_start"], p["quiet_end"]).timestamp()
        store.note(ev["id"], "rinviato: ore di quiete", end)
        return None, "quiet"
    if _count(owner, now - 3600, shadow=False, status="done") >= per_hour():
        store.note(ev["id"], "rinviato: limite orario dei trigger", now + 600)
        return None, "cap_hour"
    sch = _schedule_for(hook, agent)
    rid = uuid.uuid4().hex[:16]
    sstore.write("INSERT INTO schedule_runs (id, schedule_id, owner, trigger, status, scheduled_for, created,"
                 " checks_result) VALUES (?,?,?,?,?,?,?,?)",
                 (rid, sch["id"], owner, hook["kind"], "queued", now, now,
                  json.dumps({"trigger_event": ev["id"]})))
    store.finish(ev["id"], "done", f"eseguito: run {rid}", now=now)
    runner.wake()
    return rid, ""


async def dispatch_due(now: float) -> int:
    """The queued trigger events whose `due` has come (deferred by quiet hours or the hourly cap)."""
    from ..agents import triggers
    from . import store
    n = 0
    for r in store._rows("SELECT DISTINCT user_id FROM events WHERE source=? AND status='queued' AND due<=?",
                         (SOURCE, now)):
        for ev in store.due(r["user_id"], now, SOURCE):
            hook = triggers.get(str((ev.get("data") or {}).get("hook") or ""))
            agent = _agent(hook["agent_id"]) if hook else None
            if hook is None or agent is None:
                store.finish(ev["id"], "dropped", "trigger o agente non esistono più", rule="trigger sparito", now=now)
                continue
            try:
                rid, _why = dispatch(ev, hook, agent, now)
            except Exception:  # noqa: BLE001 - one bad event never stops the others
                log.exception("trigger dispatch")
                store.finish(ev["id"], "failed", "invio non riuscito", now=now)
                continue
            n += 1 if rid else 0
    return n


def run_block(run: Dict[str, Any]) -> str:
    """The wrapped data block of a run a trigger queued, rebuilt from the event row (the run row holds only its id)."""
    from ..agents import triggers
    from . import store
    cr = run.get("checks_result")
    ev = store.get(str(cr.get("trigger_event") or "")) if isinstance(cr, dict) else None
    if ev is None:
        return "[A trigger fired, but its data is no longer available.]"
    d = ev.get("data") or {}
    hook = triggers.get(str(d.get("hook") or "")) or {"id": str(d.get("hook") or "?"), "kind": d.get("kind") or "",
                                                     "name": ev.get("title") or ""}
    f = d.get("fields") if isinstance(d.get("fields"), dict) else {}
    return triggers.block(hook, {str(k): str(v) for k, v in f.items()})


# ── server-side events (no caller yet: sources are wired one at a time) ─────

def emit(owner: str, source: str, fields: Dict[str, Any], now: Optional[float] = None, key: str = "") -> List[Dict[str, Any]]:
    """Fire every enabled `event` hook of `owner` whose `allow` lists `source`. Returns each answer. Flag off: []."""
    from ..agents import triggers
    if not triggers.enabled():
        return []
    now = time.time() if now is None else now
    out = []
    for h in triggers.enabled_of("event"):
        if h["owner"] == owner and source.lower() in h["allow"]:
            out.append(fire(h, triggers.pick(fields, h["fields"]), now, dedupe=key))
    return out
