# SPDX-License-Identifier: MPL-2.0
"""The person's approval policy for ERI Code: (mode, category of action) -> allow | ask | deny, edited by the person.

The system defaults, the floor nobody lowers, the administrator-only categories and the rate steps are the runner's
(`code-runner/code_runner/approval_policy.py`, which applies the policy and validates it again): they are shipped here as
`approval_policy_shipped.json`, GENERATED from the runner (`brain-assist/tests/test_approval_policy_parity.py` fails when the two
differ, and its `GEN=1` run rewrites the file). Stored one record per person (`APPROVAL_POLICY_STORE`, a JSON file in /data); read by
the web and the apps (`GET /v1/app/settings/approvals`), sent to the runner with every new ERI Code session
(`meta.approval_policy`). The clients only DISPLAY it: a change is a `PUT` here, from the person's own client (`strong_caller`).

- `GET` → `{overrides, effective, defaults, floor, admin_only, never_ask_in_auto, rate, caps, admin, audit}`.
- `full_auto_allowed` (per person, default TRUE: Full-auto is open to everyone; an administrator may close it for a person, from the
  admin editor): `PUT {full_auto_allowed: bool, user?: id}` is administrator-only, checked here; `brain-assist` refuses to start or switch
  to Full-auto for a person it is closed for (`code/session_requests.request_full_auto`). It never widens anything else: the floor,
  the administrator-only server categories and the block on ERI Code's own services are the same in Full-auto, and a member still
  cannot turn the server tools on.
- `PUT {overrides?, rate?}` replaces the given part: a level below the floor, an administrator-only category by a person who is
  not one, an unknown mode/category/level or a rate outside the steps is a 422 with the field as the code.
- Every change is audited content-free: the (mode, category) pairs that changed and the new level, never a command or a path.
- Nothing here ever reads or stores what a request contained (no arguments, no commands): suggestions from the history are a
  later step and will store only normalised patterns.
"""
from __future__ import annotations

import asyncio
import json
import os
import time
from typing import Any, Dict, List, Mapping

from fastapi import APIRouter, Body, Depends

from . import strong_caller
from .auth import Principal, require_principal
from .errors import ApiError

SHIPPED: Dict[str, Any] = json.load(open(os.path.join(os.path.dirname(__file__), "approval_policy_shipped.json"), encoding="utf-8"))
MODES = tuple(SHIPPED["modes"])
LEVELS = tuple(SHIPPED["levels"])
CATEGORIES = tuple(SHIPPED["categories"])
RANK = {"allow": 0, "ask": 1, "deny": 2}
FLOOR: Dict[str, str] = dict(SHIPPED["floor"])
FLOOR_MODE: Dict[str, str] = dict(SHIPPED["floor_mode"])           # "mode:category" -> level
NON_ADMIN_MAY_AUTO = frozenset(SHIPPED["non_admin_may_auto"])      # the positive allowlist of a member (SPEC §998.4)
NON_ADMIN_AUTO_MODES = tuple(SHIPPED["non_admin_auto_modes"])
FLOOR_NON_ADMIN: Dict[str, str] = dict(SHIPPED["floor_non_admin"])  # on top of FLOOR for everyone who is not an administrator
ADMIN_ONLY = frozenset(SHIPPED["admin_only"])
FULL_AUTO_ADMIN_FLOOR = frozenset(SHIPPED["full_auto_admin_floor"])   # floored even for an administrator in Full-auto
NEVER_ASK_IN_AUTO = frozenset(SHIPPED["never_ask_in_auto"])
PRESETS: Dict[str, Dict[str, Dict[str, str]]] = {n: {m: dict(t) for m, t in v.items()} for n, v in SHIPPED["presets"].items()}
PRESET_DEFAULT: str = SHIPPED["preset_default"]
RATE_STEPS = tuple(SHIPPED["rate"]["steps"])
RATE_DEFAULT = tuple(SHIPPED["rate"]["default"])
RATE_FIXED = frozenset(SHIPPED["rate"]["fixed_for"])
MAX_AUDIT = 50
_lock = asyncio.Lock()


def default_level(mode: str, category: str) -> str:
    return SHIPPED["defaults"][mode][category]


def floor_of(mode: str, category: str, admin: bool = False) -> str:
    f = FLOOR_MODE.get(f"{mode}:{category}") or FLOOR.get(category) or "allow"
    g = None if admin else FLOOR_NON_ADMIN.get(category)
    f = g if g and RANK[g] > RANK[f] else f
    if not admin and mode in NON_ADMIN_AUTO_MODES and category not in NON_ADMIN_MAY_AUTO and RANK["ask"] > RANK[f]:
        f = "ask"                                    # not on the member's positive allowlist: a tap
    return f


def _floored(mode: str, category: str, lvl: str, admin: bool) -> str:
    if admin and mode == "full_auto" and category.startswith("host_") and category not in FULL_AUTO_ADMIN_FLOOR:
        return lvl                                       # an administrator in Full-auto, the server's own categories only
    f = floor_of(mode, category, admin)
    return f if RANK[f] > RANK[lvl] else lvl


def effective_level(mode: str, category: str, overrides: Mapping[str, Mapping[str, str]], admin: bool) -> str:
    """The same as the runner's `approval_policy.effective_level` (a test runs both over every combination): the floor binds the
    defaults too."""
    base = default_level(mode, category)
    lvl = base
    ov = ((overrides or {}).get(mode) or {}).get(category)
    if ov in LEVELS and ov != base:
        if category in NEVER_ASK_IN_AUTO and mode in ("semi_auto", "full_auto"):
            pass
        elif RANK[ov] < RANK[base] and category in ADMIN_ONLY and not admin:
            pass
        else:
            lvl = ov
    return _floored(mode, category, lvl, admin)


def preset_level(preset: str, mode: str, category: str) -> str:
    """What a preset says for a cell (the system default where it says nothing)."""
    return (PRESETS.get(preset, {}).get(mode) or {}).get(category) or default_level(mode, category)


def validate_overrides(raw: Any, admin: bool, preset: str = "") -> Dict[str, Dict[str, str]]:
    """`preset`: the person's overrides are stored as what differs from THE PRESET (so «ask» over Quiet's «allow» is a choice that is
    kept); the locks (floor, administrator-only) are always judged against the system default."""
    if raw is None:
        return {}
    if not isinstance(raw, Mapping):
        raise ApiError(422, "approvals.overrides", "overrides: an object {mode: {category: level}}")
    out: Dict[str, Dict[str, str]] = {}
    for mode, tab in raw.items():
        if mode not in MODES:
            raise ApiError(422, "approvals.mode", f"unknown mode: {str(mode)[:30]}")
        if not isinstance(tab, Mapping):
            raise ApiError(422, "approvals.overrides", "a mode holds {category: level}")
        for cat, lvl in tab.items():
            if cat not in CATEGORIES:
                raise ApiError(422, "approvals.category", f"unknown category: {str(cat)[:40]}")
            if lvl not in LEVELS:
                raise ApiError(422, "approvals.level", "a level is allow, ask or deny")
            base = default_level(mode, cat)
            if lvl == (preset_level(preset, mode, cat) if preset else base):
                continue                                    # the default (of the preset): nothing to store
            if cat in NEVER_ASK_IN_AUTO and mode in ("semi_auto", "full_auto"):
                raise ApiError(422, "approvals.reads_never_ask", f"{cat} never asks in {mode}: it is not a choice")
            if RANK[lvl] < RANK[base]:
                if cat in ADMIN_ONLY and not admin:
                    raise ApiError(403, "approvals.admin_only", f"{cat}: only an administrator makes the server's tools less strict")
                if RANK[lvl] < RANK[floor_of(mode, cat, admin)]:
                    raise ApiError(403, "approvals.floor", f"{cat}: this one always asks, in every mode")
            out.setdefault(mode, {})[cat] = lvl
    return out


def validate_rate(raw: Any) -> Dict[str, int]:
    if raw is None:
        return {}
    if not isinstance(raw, Mapping):
        raise ApiError(422, "approvals.rate", "rate: an object {category: requests per window}")
    out: Dict[str, int] = {}
    for cat, n in raw.items():
        if cat not in CATEGORIES:
            raise ApiError(422, "approvals.category", f"unknown category: {str(cat)[:40]}")
        if cat in RATE_FIXED:
            raise ApiError(403, "approvals.floor", f"{cat}: the dangerous categories keep the default cap")
        if isinstance(n, bool) or n not in RATE_STEPS:
            raise ApiError(422, "approvals.rate", f"rate: one of {', '.join(str(s) for s in RATE_STEPS)}")
        if n != RATE_DEFAULT[0]:
            out[cat] = int(n)
    return out


def _path() -> str:
    return os.getenv("APPROVAL_POLICY_STORE", "/data/approval_policy.json")


def _unavailable() -> ApiError:
    return ApiError(503, "approvals.unavailable", "the approval policy cannot be read: nothing was changed")


def _load() -> Dict[str, Any]:
    """The store. A store that does not exist yet is the first time (no policy: the defaults and the floor); a store that EXISTS
    and cannot be read, is corrupt or is not an object is an error, never «no restrictions»: whoever needs the policy fails
    closed (503), and a PUT cannot replace what it could not read."""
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


_ROLE_DROPS = frozenset({"approvals.floor", "approvals.admin_only", "approvals.reads_never_ask"})
_RECORD_KEYS = frozenset({"overrides", "rate", "full_auto_allowed", "audit", "preset"})


def _check_record(rec: Any) -> Dict[str, Any]:
    """The WHOLE stored record, structurally: an object with known keys, `overrides` {known mode: {known category: known level}},
    `rate` {known category: a step}, `full_auto_allowed` a boolean, `audit` a list of objects. ABSENT is not here (the caller
    answers `{}`); a record that is present and wrong in any part is a 503, never a record with the broken part left out
    (a corrupt record must not give back a restriction it lost, nor Full-auto it had closed)."""
    if not isinstance(rec, dict) or set(rec) - _RECORD_KEYS:
        raise _unavailable()
    ov, rate, fa, audit = rec.get("overrides", {}), rec.get("rate", {}), rec.get("full_auto_allowed", True), rec.get("audit", [])
    if not isinstance(fa, bool) or not isinstance(audit, list) or not all(isinstance(a, dict) for a in audit):
        raise _unavailable()
    if "preset" in rec and rec["preset"] not in PRESETS:
        raise _unavailable()
    if not isinstance(ov, dict) or not isinstance(rate, dict):
        raise _unavailable()
    for mode, tab in ov.items():
        if mode not in MODES or not isinstance(tab, dict):
            raise _unavailable()
        for cat, lvl in tab.items():
            if cat not in CATEGORIES or lvl not in LEVELS:
                raise _unavailable()
    for cat, n in rate.items():
        if cat not in CATEGORIES or isinstance(n, bool) or n not in RATE_STEPS:
            raise _unavailable()
    return rec


def _save(data: Dict[str, Any]) -> None:
    path = _path()
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = f"{path}.tmp{os.getpid()}"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f)
    os.replace(tmp, path)


def full_auto_allowed(user: str) -> bool:
    """Full-auto is open by default; only an explicit `False` stored by an administrator closes it."""
    try:
        return record_of(user).get("full_auto_allowed") is not False
    except ApiError:
        return False                                 # unreadable store: closed, not open


def record_of(user: str) -> Dict[str, Any]:
    """The person's record: `{}` when there is none (absent), the validated record when there is one, 503 when it is invalid."""
    data = _load()
    if str(user) not in data:
        return {}
    return _check_record(data[str(user)])


def stored(user: str, admin: bool) -> Dict[str, Any]:
    """The person's stored policy, validated again with the CURRENT role: a record that is no longer valid (or whose person lost
    the administrator role) loses the parts that are not allowed, never the whole. `overrides`: the person's own choices;
    `merged`: the preset's cells (clamped for the role) with the person's on top, which is what the runner gets."""
    rec = record_of(user)                       # structurally invalid = 503 here, before anything is applied
    preset = rec.get("preset") or PRESET_DEFAULT
    ov: Dict[str, Dict[str, str]] = {}
    for mode, tab in rec.get("overrides", {}).items():
        for cat, lvl in tab.items():
            try:
                ov = _merge(ov, validate_overrides({mode: {cat: lvl}}, admin, preset))
            except ApiError as e:
                if e.code in _ROLE_DROPS:       # the role (or a newer default) no longer allows it: dropped; only ever stricter
                    continue
                raise _unavailable() from None
    pov: Dict[str, Dict[str, str]] = {}
    for mode, tab in PRESETS[preset].items():
        for cat, lvl in tab.items():
            try:
                pov = _merge(pov, validate_overrides({mode: {cat: lvl}}, admin))
            except ApiError as e:
                if e.code not in _ROLE_DROPS:
                    raise _unavailable() from None
    try:
        rate = validate_rate(rec.get("rate"))
    except ApiError as e:
        if e.code not in _ROLE_DROPS:
            raise _unavailable() from None
        rate = {}
    return {"overrides": ov, "merged": _merge(pov, ov), "rate": rate, "preset": preset}


def _merge(a: Dict[str, Dict[str, str]], b: Dict[str, Dict[str, str]]) -> Dict[str, Dict[str, str]]:
    out = {m: dict(t) for m, t in a.items()}
    for m, t in b.items():
        out.setdefault(m, {}).update(t)
    return out


def runner_policy(user: str, admin: bool) -> Dict[str, Any]:
    """What a new ERI Code session carries (`meta.approval_policy`): the validated overrides and whether the person is an
    administrator (the runner clamps again)."""
    return {"overrides": stored(user, admin)["merged"], "admin": bool(admin)}


def rate_cap(user: str, category: str) -> int:
    """Approval requests per window the person's cap allows for this category (their step, else the default)."""
    if category in RATE_FIXED or category not in CATEGORIES:
        return RATE_DEFAULT[0]
    try:
        n = (record_of(user).get("rate") or {}).get(category)
    except ApiError:
        return RATE_DEFAULT[0]                       # unreadable store: the default (strictest) cap
    return int(n) if n in RATE_STEPS else RATE_DEFAULT[0]


def view(user: str, admin: bool) -> Dict[str, Any]:
    st = stored(user, admin)
    rec = record_of(user)
    eff = {m: {c: effective_level(m, c, st["merged"], admin) for c in CATEGORIES} for m in MODES}
    return {"preset": st["preset"], "presets": PRESETS, "preset_default": PRESET_DEFAULT,
            "overrides": st["overrides"], "effective": eff, "defaults": SHIPPED["defaults"], "modes": list(MODES),
            "levels": list(LEVELS), "categories": list(CATEGORIES), "floor": FLOOR, "floor_mode": FLOOR_MODE,
            "admin_only": sorted(ADMIN_ONLY), "never_ask_in_auto": sorted(NEVER_ASK_IN_AUTO),
            "rate": {"default": list(RATE_DEFAULT), "steps": list(RATE_STEPS), "fixed_for": sorted(RATE_FIXED), "caps": st["rate"]},
            "full_auto_allowed": full_auto_allowed(user),
            "admin": bool(admin), "audit": list(rec.get("audit") or [])[-MAX_AUDIT:]}


async def put(user: str, body: Mapping[str, Any], admin: bool, by: str) -> Dict[str, Any]:
    for k in body:
        if k not in ("overrides", "rate", "full_auto_allowed", "user", "preset"):
            raise ApiError(422, "approvals.unknown", f"unknown field: {str(k)[:40]}")
    if "full_auto_allowed" in body or "user" in body:
        if not admin:
            raise ApiError(403, "approvals.admin_only", "only an administrator opens or closes Full-auto for a person")
        if "full_auto_allowed" not in body or not isinstance(body["full_auto_allowed"], bool):
            raise ApiError(422, "approvals.full_auto_allowed", "full_auto_allowed is true or false")
        target = str(body.get("user") or user).strip().lower()
        if not target or len(target) > 64 or not target.replace("-", "").replace("_", "").replace(".", "").isalnum():
            raise ApiError(422, "approvals.user", "user: a person id")
        if set(body) - {"full_auto_allowed", "user"}:
            raise ApiError(422, "approvals.unknown", "full_auto_allowed is set on its own")
        async with _lock:
            record_of(target)                                   # an invalid record is refused here, not overwritten
            data = _load()
            rec = data.setdefault(target, {})
            if (rec.get("full_auto_allowed") is not False) != body["full_auto_allowed"]:
                rec["full_auto_allowed"] = body["full_auto_allowed"]
                rec["audit"] = (list(rec.get("audit") or []) + [{"at": int(time.time()), "by": by, "changes": [
                    {"mode": "full_auto", "category": "*", "level": "open" if body["full_auto_allowed"] else "closed"}]}])[-MAX_AUDIT:]
                _save(data)
        return view(target, False) if target != user else view(user, admin)
    async with _lock:
        before = stored(user, admin)                           # an invalid record is a 503 here: nothing is replaced
        data = _load()
        rec = data.setdefault(str(user), {})
        changes: List[Dict[str, str]] = []
        new_preset = before["preset"]
        if "preset" in body:
            if body["preset"] not in PRESETS:
                raise ApiError(422, "approvals.preset", f"preset: one of {', '.join(PRESETS)}")
            new_preset = body["preset"]
            if new_preset != before["preset"]:
                changes.append({"mode": "*", "category": "*", "level": f"preset:{new_preset}"})
            rec["preset"] = new_preset
        if "overrides" in body or "preset" in body:
            # the person's own cells are kept (they are choices) unless the new body replaces them; they are stored against the preset
            raw = body["overrides"] if "overrides" in body else before["overrides"]
            new = validate_overrides(raw, admin, new_preset)
            for m in MODES:
                for c in CATEGORIES:
                    a, b = (before["overrides"].get(m) or {}).get(c), (new.get(m) or {}).get(c)
                    if a != b:
                        changes.append({"mode": m, "category": c, "level": b or "default"})
            rec["overrides"] = new
        if "rate" in body:
            newr = validate_rate(body["rate"])
            for c in CATEGORIES:
                if before["rate"].get(c) != newr.get(c):
                    changes.append({"mode": "*", "category": c, "level": f"rate:{newr.get(c, RATE_DEFAULT[0])}"})
            rec["rate"] = newr
        if changes:
            rec["audit"] = (list(rec.get("audit") or []) + [{"at": int(time.time()), "by": by, "changes": changes[:60]}])[-MAX_AUDIT:]
        _save(data)
    return view(user, admin)


router = APIRouter(prefix="/v1/app/settings/approvals")


def _kind(p: Principal) -> str:
    return "web" if (p.token_name or "").lower().startswith("web:") else "app"


def _personal(p: Principal) -> str:
    from . import spaces
    if getattr(p, "space", None) is not None:
        raise ApiError(403, "approvals.personal_only", "this policy is the person's own: change it from your own session")
    return str(spaces.person(p) or p.user_id)


@router.get("")
async def get_policy(p: Principal = Depends(require_principal)):
    from . import authz
    return view(_personal(p), await authz.is_admin(p))


@router.put("")
async def put_policy(body: Dict[str, Any] = Body(...), p: Principal = Depends(require_principal)):
    from . import authz
    user = _personal(p)
    strong_caller.names_ok(p, "approvals.not_allowed", "change the approval policy")
    return await put(user, body, await authz.is_admin(p), _kind(p))
