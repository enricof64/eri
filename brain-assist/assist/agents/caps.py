# SPDX-License-Identifier: AGPL-3.0-only
"""Per-agent caps with `stops: unattended` semantics (SPEC §425, work package W5).

Caps only ever stop UNATTENDED work (a schedule's tick, later a trigger or a hand-off) BEFORE it starts:

* a person's message to the agent always runs: nothing in the chat path imports this module;
* a turn is never cut mid-way: the check runs once, before the model is called; the per-run caps of §264
  (`autonomy.caps()`) are the only thing inside a run, and they are not touched here;
* at `AGENT_CAPS_WARN_PCT` (80) of a cap one warning line goes into the agent's home channel (once per period);
* at 100 % the next unattended run is `skipped` with ONE line (once per period), the following ones silently;
* a «Run now» (`trigger = manual`) is a person's request: it counts in the meter but is never blocked.

Caps live in `agents.meta.caps` ({"daily_runs": int, "monthly_tokens": int, "stops": "unattended"}); the money cap is
the existing `agents.meta.budget.monthly` (§264.4), exposed as `caps.monthly_amount`: there is no second money cap.
The usage counters are `agents.meta.usage` (per-day runs, per-month tokens), written only by system code after a run:
`schedule_runs` keeps just the last 50 runs of a schedule, too few to sum a month of an hourly one.

Everything is behind flags read at call time and OFF by default (flag off = the code path is today's, byte for byte).
Nothing here is writable by a model-callable tool: the fields change only through `PATCH /v1/agents/{id}` by a person
who may edit the agent, and are never read from conversation, mail or tool-result text.
"""
from __future__ import annotations

import logging
import os
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Dict, Optional
from zoneinfo import ZoneInfo

from ..errors import ApiError

log = logging.getLogger("brain-assist.agents.caps")

ROSTER_ENV = "AGENT_ROSTER_ENABLED"
HOME_ENV = "AGENT_HOME_CHANNEL"
ENFORCE_ENV = "AGENT_CAPS_UNATTENDED"
WARN_ENV = "AGENT_CAPS_WARN_PCT"
STOPS = "unattended"
MAX_DAILY_RUNS = 1000
MAX_MONTHLY_TOKENS = 10_000_000_000

TEXTS = {
    "warn": {"it": "Attenzione: questo agente ha usato il {pct}% del limite {what} ({used} su {cap}). Al 100% le esecuzioni "
                   "automatiche si fermano; i tuoi messaggi continuano a ricevere risposta.",
             "en": "Heads up: this agent has used {pct}% of its {what} limit ({used} of {cap}). At 100% unattended runs "
                   "stop; your own messages are still answered.",
             "fr": "Attention : cet agent a utilisé {pct} % de sa limite {what} ({used} sur {cap}). À 100 %, les exécutions "
                   "automatiques s'arrêtent ; vos messages reçoivent toujours une réponse."},
    "stop_daily_runs": {"it": "limite giornaliera di {cap} esecuzioni automatiche raggiunta",
                        "en": "the daily limit of {cap} unattended runs is reached",
                        "fr": "la limite quotidienne de {cap} exécutions automatiques est atteinte"},
    "stop_monthly_tokens": {"it": "limite mensile di {cap} token raggiunto",
                            "en": "the monthly limit of {cap} tokens is reached",
                            "fr": "la limite mensuelle de {cap} jetons est atteinte"},
    "what_daily_runs": {"it": "giornaliero di esecuzioni", "en": "daily runs", "fr": "quotidienne d'exécutions"},
    "what_monthly_tokens": {"it": "mensile di token", "en": "monthly token", "fr": "mensuelle de jetons"},
}


def t(key: str, **kw: Any) -> str:
    from ..schedules.texts import lang
    d = TEXTS[key]
    return d.get(lang(), d["en"]).format(**kw)


def _flag(name: str) -> bool:
    return os.getenv(name, "").strip().lower() in ("1", "true", "yes", "on")


def roster_enabled() -> bool:
    return _flag(ROSTER_ENV)


def home_enabled() -> bool:
    return _flag(HOME_ENV)


def enforced() -> bool:
    """Caps stop unattended runs (otherwise they are stored, shown and counted, never enforced)."""
    return _flag(ENFORCE_ENV)


def surface() -> bool:
    """Any of the three flags: the `caps` field is accepted and shown, the usage is counted."""
    return roster_enabled() or home_enabled() or enforced()


def warn_pct() -> int:
    try:
        v = int(float(os.getenv(WARN_ENV, "80")))
    except ValueError:
        return 80
    return v if 1 <= v <= 99 else 80


def capabilities() -> Dict[str, Any]:
    """Flags the clients may show, added to the catalogue's `autonomy` block ONLY when on (off: nothing added)."""
    out: Dict[str, Any] = {}
    if roster_enabled():
        out["roster"] = True
    if home_enabled():
        out["home_channel"] = True
    if surface():
        out["caps"] = True
    if enforced():
        out["caps_enforced"] = True
    return out


# ── the stored fields ───────────────────────────────────────────────────────

def _cap_int(raw: Any, name: str, top: int) -> Optional[int]:
    if raw is None or raw == "":
        return None
    if isinstance(raw, bool):
        raise ApiError(422, "agents.caps_invalid", f"caps.{name} must be a whole number")
    try:
        f = float(raw)
    except (TypeError, ValueError):
        raise ApiError(422, "agents.caps_invalid", f"caps.{name} must be a whole number")
    if f != int(f) or not (0 < f <= top):
        raise ApiError(422, "agents.caps_invalid", f"caps.{name} must be a whole number between 1 and {top}")
    return int(f)


def apply(meta: Optional[Dict[str, Any]], raw: Any) -> Dict[str, Any]:
    """`meta` with the caps present in `raw` set (a number) or cleared (null). Keys that are absent stay as they are.
    `monthly_amount` is the money cap of §264.4 (`meta.budget.monthly`). 404 while no W5 flag is on."""
    if not surface():
        raise ApiError(404, "agents.caps_off", "agent caps are not enabled on this server")
    from . import autonomy
    out = dict(meta or {})
    if raw in (None, {}):
        out.pop("caps", None)
        return out
    if not isinstance(raw, dict):
        raise ApiError(422, "agents.caps_invalid", "caps must be an object")
    unknown = set(raw) - {"daily_runs", "monthly_tokens", "monthly_amount", "stops"}
    if unknown:
        raise ApiError(422, "agents.caps_invalid", f"unknown caps field: {sorted(unknown)[0]}")
    cur = dict(out.get("caps") or {})
    if "stops" in raw and raw["stops"] not in (None, STOPS):
        raise ApiError(422, "agents.caps_invalid", "caps.stops must be «unattended»")
    for key, top in (("daily_runs", MAX_DAILY_RUNS), ("monthly_tokens", MAX_MONTHLY_TOKENS)):
        if key in raw:
            v = _cap_int(raw[key], key, top)
            if v is None:
                cur.pop(key, None)
            else:
                cur[key] = v
    if "monthly_amount" in raw:
        b = autonomy.clean_budget({"monthly": raw["monthly_amount"]} if raw["monthly_amount"] not in (None, "") else None)
        if b:
            out["budget"] = b
        else:
            out.pop("budget", None)
    if cur:
        cur["stops"] = STOPS
        out["caps"] = cur
    else:
        out.pop("caps", None)
    return out


def public(meta: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """The caps of an agent for its public JSON; None when no W5 flag is on or nothing is set (key absent)."""
    if not surface():
        return None
    m = meta or {}
    c = m.get("caps") if isinstance(m.get("caps"), dict) else {}
    b = m.get("budget") if isinstance(m.get("budget"), dict) else {}
    out = {k: c[k] for k in ("daily_runs", "monthly_tokens") if c.get(k)}
    if b.get("monthly"):
        out["monthly_amount"] = b["monthly"]
    if not out:
        return None
    out["stops"] = STOPS
    return out


# ── usage ───────────────────────────────────────────────────────────────────

def _tz() -> ZoneInfo:
    from ..schedules.runner import cfg
    return ZoneInfo(cfg()["tz"])


def day_key(now: float) -> str:
    return datetime.fromtimestamp(now, _tz()).strftime("%Y-%m-%d")


def month_key(now: float) -> str:
    return datetime.fromtimestamp(now, _tz()).strftime("%Y-%m")


def usage_of(meta: Optional[Dict[str, Any]], now: float) -> Dict[str, int]:
    """`{"runs_today", "month_tokens"}` from the stored counters (a counter of an earlier period reads 0)."""
    u = (meta or {}).get("usage") if isinstance((meta or {}).get("usage"), dict) else {}
    return {"runs_today": int(u.get("runs") or 0) if u.get("day") == day_key(now) else 0,
            "month_tokens": int(u.get("tokens") or 0) if u.get("month") == month_key(now) else 0}


def _mutate_meta(agent_id: str, fn) -> None:
    from . import service as svc
    st = svc.store()
    a = st.get(agent_id)
    if a is None:
        return
    meta = dict(a.get("meta") or {})
    fn(meta)
    st.update(agent_id, {"meta": meta})


def note_start(agent_id: str, now: float) -> None:
    """An unattended or manual run of this agent starts: it counts in today's runs. Never raises."""
    if not surface():
        return

    def f(meta: Dict[str, Any]) -> None:
        u = dict(meta.get("usage") or {})
        if u.get("day") != day_key(now):
            u["day"], u["runs"] = day_key(now), 0
        u["runs"] = int(u.get("runs") or 0) + 1
        meta["usage"] = u
    try:
        _mutate_meta(agent_id, f)
    except Exception:  # noqa: BLE001 - a counter never fails a run
        log.exception("agent %s: run counter", agent_id)


def note_tokens(agent_id: str, tokens: int, now: float) -> None:
    if not surface() or tokens <= 0:
        return

    def f(meta: Dict[str, Any]) -> None:
        u = dict(meta.get("usage") or {})
        if u.get("month") != month_key(now):
            u["month"], u["tokens"] = month_key(now), 0
        u["tokens"] = int(u.get("tokens") or 0) + int(tokens)
        meta["usage"] = u
    try:
        _mutate_meta(agent_id, f)
    except Exception:  # noqa: BLE001
        log.exception("agent %s: token counter", agent_id)


def meter(agent: Dict[str, Any], now: Optional[float] = None) -> Dict[str, Any]:
    """The roster's `usage` block: used, caps, percentages and whether a warning/stop applies."""
    now = time.time() if now is None else now
    meta = agent.get("meta") or {}
    u = usage_of(meta, now)
    c = meta.get("caps") if isinstance(meta.get("caps"), dict) else {}
    b = meta.get("budget") if isinstance(meta.get("budget"), dict) else {}
    out: Dict[str, Any] = {"runs_today": u["runs_today"], "cap_runs": c.get("daily_runs"),
                           "month_tokens": u["month_tokens"], "cap_tokens": c.get("monthly_tokens"),
                           "cap_amount": b.get("monthly")}
    pcts = {}
    for kind, used, cap in (("daily_runs", u["runs_today"], c.get("daily_runs")),
                            ("monthly_tokens", u["month_tokens"], c.get("monthly_tokens"))):
        if cap:
            pcts[kind] = int(100 * used / float(cap))
    out["warn"] = any(warn_pct() <= v < 100 for v in pcts.values())
    out["blocked"] = any(v >= 100 for v in pcts.values())
    return out


# ── the check before an unattended run ──────────────────────────────────────

@dataclass
class Stop:
    reason: str
    kind: str
    period: str
    first: bool          # the first skip of this period: it is told (a line and a push); the next ones are silent


def _state(meta: Dict[str, Any], which: str) -> Dict[str, str]:
    cs = meta.get("caps_state") if isinstance(meta.get("caps_state"), dict) else {}
    d = cs.get(which)
    return d if isinstance(d, dict) else {}


def _mark(agent_id: str, which: str, kind: str, period: str) -> None:
    def f(meta: Dict[str, Any]) -> None:
        cs = dict(meta.get("caps_state") or {})
        d = dict(cs.get(which) or {})
        d[kind] = period
        cs[which] = d
        meta["caps_state"] = cs
    try:
        _mutate_meta(agent_id, f)
    except Exception:  # noqa: BLE001
        log.exception("agent %s: caps state", agent_id)


def check_unattended(run: Dict[str, Any], agent: Optional[Dict[str, Any]], now: float) -> Optional[Stop]:
    """Why this unattended run must not start, or None. Only with `AGENT_CAPS_UNATTENDED`; a manual run, an agent
    without caps and caps without `stops: unattended` never stop. Called ONCE, before the model; never mid-run."""
    if not enforced() or not agent or (run or {}).get("trigger") == "manual":
        return None
    meta = agent.get("meta") or {}
    c = meta.get("caps") if isinstance(meta.get("caps"), dict) else {}
    if not c or c.get("stops") != STOPS:
        return None
    u = usage_of(meta, now)
    for kind, used, period in (("daily_runs", u["runs_today"], day_key(now)),
                               ("monthly_tokens", u["month_tokens"], month_key(now))):
        cap = c.get(kind)
        if cap and used >= int(cap):
            first = _state(meta, "stopped").get(kind) != period
            if first:
                _mark(agent["id"], "stopped", kind, period)
            return Stop(reason=t(f"stop_{kind}", cap=cap), kind=kind, period=period, first=first)
    return None


def warnings(agent: Dict[str, Any], now: float) -> list:
    """The warning lines to post now (one per cap that crossed `AGENT_CAPS_WARN_PCT` and not yet told this period);
    they are marked as told. [] when none, when nothing is capped or when the caps are not enforced."""
    if not enforced():
        return []
    from . import service as svc
    fresh = svc.store().get(agent["id"]) or agent
    meta = fresh.get("meta") or {}
    c = meta.get("caps") if isinstance(meta.get("caps"), dict) else {}
    if not c:
        return []
    u = usage_of(meta, now)
    out = []
    for kind, used, period in (("daily_runs", u["runs_today"], day_key(now)),
                               ("monthly_tokens", u["month_tokens"], month_key(now))):
        cap = c.get(kind)
        if not cap:
            continue
        pct = int(100 * used / float(cap))
        if warn_pct() <= pct < 100 and _state(meta, "warned").get(kind) != period:
            _mark(agent["id"], "warned", kind, period)
            out.append(t("warn", pct=pct, what=t(f"what_{kind}"), used=used, cap=cap))
    return out
