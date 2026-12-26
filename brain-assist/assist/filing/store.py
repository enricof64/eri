# SPDX-License-Identifier: MPL-2.0
"""The person's own filing settings (SPEC §999.2b): stored per person in brain-assist (`FILING_SETTINGS_STORE`, a JSON file in /data),
read and written only through `/v1/app/settings/filing`.

Same shape of rules as the approval policy store (`approval_policy_settings.py`): a store that EXISTS and cannot be read is an error
(503), never «defaults»; every PUT validates the WHOLE record; every change is audited with the FIELDS that changed, never a value
that could carry a name; a change replaces nothing it could not read.

Decisions of the owner (2026-12-24) built into the defaults and the validation:
  - `auto` / `silent` can be asked for ANY space, but only after the evaluation gate (SPEC §999.11): until `gate_passed` says so a PUT
    that sets one is `409 filing.gate_not_passed`. In this slice there is no shadow data yet, so the gate is closed everywhere.
  - the daily digest is one push at 18:30, at most 3 cards a day; the weekly «sistemiamo» session is Sunday morning;
  - the auto threshold is 0.92; renames are proposed only in the weekly session (`rename: weekly`), never on a card.
"""
from __future__ import annotations

import asyncio
import copy
import json
import os
import re
import time
from typing import Any, Dict, List, Mapping

from ..errors import ApiError
from . import policy as P

DEFAULTS: Dict[str, Any] = {
    "enabled": False,
    "spaces": {},
    "modes": {"default": "ask", "by_space_source": {}},
    "thresholds": {"auto": 0.92, "propose": 0.55},
    "cross_space_router": [],
    "digest": {"time": "18:30", "channel": "push", "max_cards_per_day": 3},
    "weekly_session": {"day": "sun", "time": "10:30", "minutes": 5},
    "accessibility": {"plain_words": True, "voice_first": False, "one_card_at_a_time": True, "read_aloud": False},
    "rename": "weekly",
}
MAX_AUDIT = 50
MAX_SPACES = 100
DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
_TIME = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
_SPACE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")      # a Files space name (a slug: it rides in a URL path)
_lock = asyncio.Lock()


def _unavailable() -> ApiError:
    return ApiError(503, "filing.unavailable", "the filing settings cannot be read: nothing was changed")


def _bad(field: str, why: str = "invalid") -> ApiError:
    return ApiError(422, f"filing.{why}", f"{field}: not valid")


def _path() -> str:
    return os.getenv("FILING_SETTINGS_STORE", "/data/filing_settings.json")


def mode() -> str:
    """`FILING_MODE`: `off` (default: the routes answer 409 `filing.off`), `propose` (settings and policy exist, nothing is moved) or
    `live`. Anything else is `off`. The kill switch of SPEC §999.7."""
    v = (os.getenv("FILING_MODE") or "off").strip().lower()
    return v if v in ("off", "propose", "live") else "off"


def files_url() -> str:
    return (os.getenv("FILING_FILES_URL") or os.getenv("MAIL_FILING_FILES_URL") or "").strip().rstrip("/")


def _load() -> Dict[str, Any]:
    try:
        with open(_path(), encoding="utf-8") as f:
            d = json.load(f)
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        raise _unavailable() from None
    if not isinstance(d, dict):
        raise _unavailable()
    return d


def _save(data: Dict[str, Any]) -> None:
    path = _path()
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = f"{path}.tmp{os.getpid()}"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f)
    os.replace(tmp, path)


def gate_passed(person: str, space: str) -> bool:
    """The evaluation gate of SPEC §999.11 for one (person, space): shadow for FILING_SHADOW_DAYS and ≥ 50 answered shadow decisions agreeing
    with the person at ≥ 95% (`filing.gate`). Anything that cannot be measured is «no», never «yes by default»."""
    from . import gate as G
    from .cards import CardStore
    try:
        return G.gate(CardStore(), person, space).passed
    except Exception:                                               # an unreadable card store: closed
        return False


def gates(person: str) -> List[Dict[str, Any]]:
    """Per allowed space, the numbers behind the gate (for the status page)."""
    from . import gate as G
    from .cards import CardStore
    st = CardStore()
    return [G.gate(st, person, sp).view() for sp in sorted(k for k, v in settings_of(person)["spaces"].items() if v.get("allow"))]


async def force_ask(person: str, spaces: List[str], by: str) -> List[str]:
    """Put every `auto` / `silent` entry of these spaces back to `ask` (the circuit breaker; never needs the gate: it only closes things).
    Returns the spaces that changed; one audit line names the field, never a value."""
    async with _lock:
        before = settings_of(person)
        by_ss = dict(before["modes"]["by_space_source"])
        changed = sorted({k.partition(":")[0] for k, v in by_ss.items() if k.partition(":")[0] in spaces and v != "ask"})
        if not changed:
            return []
        for k in list(by_ss):
            if k.partition(":")[0] in changed:
                by_ss[k] = "ask"
        new = copy.deepcopy(before)
        new["modes"] = {"default": "ask", "by_space_source": by_ss}
        data = _load()
        rec = data.setdefault(str(person), {})
        rec["settings"] = new
        rec["audit"] = (list(rec.get("audit") or []) + [{"at": int(time.time()), "by": by, "fields": ["modes"]}])[-MAX_AUDIT:]
        _save(data)
        return changed


def enabled_people() -> List[str]:
    out = []
    for who, rec in _load().items():
        if isinstance(rec, dict) and (rec.get("settings") or {}).get("enabled") is True:
            out.append(str(who))
    return sorted(out)


def _validate(raw: Any, person: str, before: Mapping[str, Any]) -> Dict[str, Any]:
    allowed = tuple(DEFAULTS)
    if not isinstance(raw, dict):
        raise _bad("settings", "not_object")
    for k in raw:
        if k not in allowed:
            raise ApiError(422, "filing.unknown", f"unknown field: {str(k)[:40]}")
    out = copy.deepcopy(dict(before))
    if "enabled" in raw:
        if not isinstance(raw["enabled"], bool):
            raise _bad("enabled")
        out["enabled"] = raw["enabled"]
    if "spaces" in raw:
        sp = raw["spaces"]
        if not isinstance(sp, dict) or len(sp) > MAX_SPACES:
            raise _bad("spaces")
        cleaned: Dict[str, Any] = {}
        for name, v in sp.items():
            if not isinstance(name, str) or not _SPACE.match(name) or not isinstance(v, dict) or set(v) - {"allow"} or not isinstance(v.get("allow", False), bool):
                raise _bad("spaces")
            cleaned[name] = {"allow": bool(v.get("allow", False))}
        out["spaces"] = cleaned
    if "modes" in raw:
        m = raw["modes"]
        if not isinstance(m, dict) or set(m) - {"default", "by_space_source"}:
            raise _bad("modes")
        new = {"default": m.get("default", out["modes"]["default"]), "by_space_source": dict(m.get("by_space_source", out["modes"]["by_space_source"]))}
        if new["default"] != "ask":
            raise ApiError(422, "filing.default_mode", "modes.default stays ask: a mode is chosen per space and source")
        if not isinstance(new["by_space_source"], dict) or len(new["by_space_source"]) > 200:
            raise _bad("modes.by_space_source")
        for key, val in new["by_space_source"].items():
            space, _, src = str(key).partition(":")
            if not _SPACE.match(space) or src not in P.SOURCES or val not in P.MODES:
                raise _bad("modes.by_space_source")
            if val != "ask" and before["modes"]["by_space_source"].get(key) != val and not gate_passed(person, space):
                raise ApiError(409, "filing.gate_not_passed", "auto and silent open for a space only after the evaluation gate")
        out["modes"] = new
    if "thresholds" in raw:
        t = raw["thresholds"]
        if not isinstance(t, dict) or set(t) - {"auto", "propose"}:
            raise _bad("thresholds")
        a, p = t.get("auto", out["thresholds"]["auto"]), t.get("propose", out["thresholds"]["propose"])
        if any(isinstance(x, bool) or not isinstance(x, (int, float)) for x in (a, p)) or not (0.5 <= a <= 1.0) or not (0.1 <= p < a):
            raise ApiError(422, "filing.thresholds", "thresholds: 0.5 <= auto <= 1 and 0.1 <= propose < auto")
        out["thresholds"] = {"auto": float(a), "propose": float(p)}
    if "cross_space_router" in raw:
        out["cross_space_router"] = _router(raw["cross_space_router"])
    if "digest" in raw:
        d = raw["digest"]
        if not isinstance(d, dict) or set(d) - {"time", "channel", "max_cards_per_day"}:
            raise _bad("digest")
        tm, ch, mx = d.get("time", out["digest"]["time"]), d.get("channel", "push"), d.get("max_cards_per_day", out["digest"]["max_cards_per_day"])
        if not isinstance(tm, str) or not _TIME.match(tm) or ch != "push" or isinstance(mx, bool) or not isinstance(mx, int) or not 1 <= mx <= 10:
            raise _bad("digest")                                  # push only (owner decision): no WhatsApp, no e-mail
        out["digest"] = {"time": tm, "channel": "push", "max_cards_per_day": mx}
    if "weekly_session" in raw:
        w = raw["weekly_session"]
        if not isinstance(w, dict) or set(w) - {"day", "time", "minutes"}:
            raise _bad("weekly_session")
        dy, tm, mi = w.get("day", out["weekly_session"]["day"]), w.get("time", out["weekly_session"]["time"]), w.get("minutes", out["weekly_session"]["minutes"])
        if dy not in DAYS or not isinstance(tm, str) or not _TIME.match(tm) or isinstance(mi, bool) or not isinstance(mi, int) or not 3 <= mi <= 20:
            raise _bad("weekly_session")
        out["weekly_session"] = {"day": dy, "time": tm, "minutes": mi}
    if "accessibility" in raw:
        a = raw["accessibility"]
        if not isinstance(a, dict) or set(a) - set(DEFAULTS["accessibility"]) or not all(isinstance(v, bool) for v in a.values()):
            raise _bad("accessibility")
        out["accessibility"] = {**out["accessibility"], **a}
    if "rename" in raw:
        if raw["rename"] not in P.RENAME:
            raise _bad("rename")
        out["rename"] = raw["rename"]
    return out


def _router(raw: Any) -> List[Dict[str, Any]]:
    if not isinstance(raw, list) or len(raw) > P.MAX_ROUTER:
        raise _bad("cross_space_router")
    out = []
    for i, r in enumerate(raw):
        if not isinstance(r, dict) or set(r) - {"when", "then"} or not isinstance(r.get("when"), dict) or not isinstance(r.get("then"), dict):
            raise _bad(f"cross_space_router[{i}]")
        when, then = r["when"], r["then"]
        if not when or set(when) - {"doc_type", "source", "sender_domain", "correspondent"}:
            raise _bad(f"cross_space_router[{i}].when")
        w: Dict[str, Any] = {}
        for k, v in when.items():
            if not isinstance(v, list) or not v or len(v) > 20 or not all(isinstance(x, str) and 0 < len(x) <= 64 and x.isprintable() for x in v):
                raise _bad(f"cross_space_router[{i}].when.{k}")
            if k == "source" and not set(v) <= set(P.SOURCES):
                raise _bad(f"cross_space_router[{i}].when.source")
            w[k] = v
        if set(then) - {"space", "per_key"} or not isinstance(then.get("space"), str) or not _SPACE.match(then["space"]):
            raise _bad(f"cross_space_router[{i}].then")
        t: Dict[str, Any] = {"space": then["space"]}
        if "per_key" in then:
            if not isinstance(then["per_key"], str) or not re.match(r"^[a-z0-9_.:-]{1,64}$", then["per_key"]):
                raise _bad(f"cross_space_router[{i}].then.per_key")
            t["per_key"] = then["per_key"]
        out.append({"when": w, "then": t})
    return out


def record_of(person: str) -> Dict[str, Any]:
    rec = _load().get(str(person))
    if rec is None:
        return {}
    if not isinstance(rec, dict) or not isinstance(rec.get("settings", {}), dict) or not isinstance(rec.get("audit", []), list):
        raise _unavailable()
    return rec


def settings_of(person: str) -> Dict[str, Any]:
    """The stored settings over the defaults. An invalid stored record is a 503 (fail closed), never the defaults."""
    rec = record_of(person)
    stored = rec.get("settings") or {}
    try:
        return _validate(stored, person, DEFAULTS) if stored else copy.deepcopy(DEFAULTS)
    except ApiError:
        raise _unavailable() from None


def view(person: str) -> Dict[str, Any]:
    rec = record_of(person)
    return {"settings": settings_of(person), "defaults": DEFAULTS, "mode": mode(), "gate": {"passed": False, "needs": "50 decisions at 95%", "spaces": gates(person)},
            "choices": {"modes": list(P.MODES), "sources": list(P.SOURCES), "days": list(DAYS), "rename": list(P.RENAME)},
            "legacy_hints": legacy_hints(person), "audit": list(rec.get("audit") or [])[-MAX_AUDIT:]}


async def put(person: str, body: Mapping[str, Any], by: str) -> Dict[str, Any]:
    async with _lock:
        before = settings_of(person)                              # an unreadable record is a 503 here: nothing is replaced
        new = _validate(body, person, before)
        data = _load()
        rec = data.setdefault(str(person), {})
        changed = sorted(k for k in DEFAULTS if new.get(k) != before.get(k))
        if changed:
            rec["settings"] = new
            rec["audit"] = (list(rec.get("audit") or []) + [{"at": int(time.time()), "by": by, "fields": changed}])[-MAX_AUDIT:]
            _save(data)
    return view(person)


def legacy_hints(person: str) -> List[Dict[str, str]]:
    """Folder hints a person wrote for the mail-attachment filer (SPEC §941.3.8), as PROPOSALS for `about` lines of the space policy:
    `[{uid, text}]`. Read only; the person approves each one once because a space policy can be shared and nothing is copied silently."""
    try:
        from ..mailclient import filing as F
        hints = F.load_prefs(person).get("hints") or {}
    except Exception:                                              # the mail store may be absent or locked: no proposals, no error
        return []
    out = []
    for uid, h in list(hints.items())[:100]:
        text = F.clean_hint(h).get("text", "")
        if isinstance(uid, str) and text:
            out.append({"uid": uid, "text": text})
    return out
