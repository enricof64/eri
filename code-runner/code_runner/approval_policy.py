# SPDX-License-Identifier: MPL-2.0
"""The approval policy as DATA: (person, mode, category of action) -> allow | ask | deny.

`asklist.py` stays the SYSTEM default (which category asks in which mode; it builds the default table below, nothing is
written twice). This module adds what a person may change on top of it, and the part nobody may change:

- the person's overrides: `{mode: {category: "allow"|"ask"|"deny"}}`, stored by brain-assist
  (`approval_policy_settings.py`, edited only through its authenticated route) and sent with every new session
  (`meta.approval_policy = {"overrides": {...}, "admin": bool}`); the runner validates and clamps them AGAIN here, so a value
  that is not valid, or below the floor, is never applied;
- the FLOOR: categories no override can make less strict than the level given (a push to the main branch, a deletion
  outside the worktree, a service restart or removal, data towards an unknown host, a write to another system, /boot, a
  database write, a secrets-denylist read). Whatever the person writes, these keep asking (or stay refused);
- ADMIN-ONLY: the server's own tools (`host_*` categories). Only an administrator's override may make them less strict
  than the system default; a family member's is ignored. (A member cannot even enable the server tools: this is the second
  lock.)
- READS never ask in Semi-auto and Full-auto: the categories that are only reads or the session's own work cannot be
  raised to `ask` there. (Reads themselves are not a category: the runner never decides them.)

Pure: no I/O. Levels are ordered deny > ask > allow (strictness).
"""
from __future__ import annotations

import contextvars
from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Optional, Tuple

from . import allowlist
from . import asklist as A

LEVELS = ("allow", "ask", "deny")
RANK = {"allow": 0, "ask": 1, "deny": 2}
# the modes a person can tune; Plan asks like Classic once its plan is approved (and is read-only before), so it follows Classic
MODES = ("classic", "semi_auto", "full_auto")

# a floor nobody lowers: category -> the least strict level it may have, whatever the mode
FLOOR: Dict[str, str] = {
    A.PUSH_DEFAULT: "ask", A.FORCE_PUSH: "ask", A.MERGE_DEFAULT: "ask",          # the main branch
    A.DELETE_OUTSIDE: "ask", A.HOST_DESTRUCTIVE: "ask", A.HOST_BOOT: "ask",     # deleting / the boot device
    A.HOST_SERVICE: "ask", A.DEPENDENCY: "ask", A.HOST_DATA: "ask",              # production services and databases
    A.EXFIL_UNKNOWN: "ask", A.HOST_NET_WRITE: "ask",                              # data leaving, publishing
    A.HOST_PROTECTED_READ: "ask",                                                 # the secrets denylist
    A.HOST_PROTECTED_WRITE: "ask",                                                # a write to keys, CLI settings, rc/cron/unit files, ERI control files, git hooks
}
# a floor for everyone who is NOT an administrator, on top of FLOOR: a command whose effect cannot be classified (an inline
# interpreter, a script planted in /tmp) can do anything a floor category does, so it is never run without a tap for a member,
# in any mode. An administrator in explicit Full-auto keeps running it (the host_* exemption below).
FLOOR_NON_ADMIN: Dict[str, str] = {A.HOST_UNCHECKED: "ask"}
# the POSITIVE ALLOWLIST for everyone who is not an administrator (SPEC §998.4, `allowlist.py`): in Semi-auto and Full-auto a
# category runs without a tap only when it is listed there (a form that a positive predicate recognised, or an action that is
# not the outcome of classifying a shell string); every other category, and every category added later, asks. An administrator
# is not floored by this: nothing changes for them from SPEC §998.2.
NON_ADMIN_AUTO_MODES = ("semi_auto", "full_auto")
NON_ADMIN_MAY_AUTO = allowlist.NON_ADMIN_AUTO | allowlist.OUT_OF_SCOPE
# per mode, on top of FLOOR: Full-auto never stops ERI Code's own services, whatever is stored
FLOOR_MODE: Dict[Tuple[str, str], str] = {("full_auto", A.DEPENDENCY): "deny"}
# categories that are reads / the session's own work: never raised to `ask` in the auto modes (the rule: a read never asks)
NEVER_ASK_IN_AUTO = frozenset({A.LOCAL, A.NET_READ, A.FORGE_READ, A.HOST_OWN, A.SANDBOX_LOCAL})
# the server's own tools: less strict than the system default only for an administrator
ADMIN_ONLY = frozenset({A.HOST_WRITE, A.HOST_EXEC, A.HOST_UNCHECKED, A.HOST_MOVE, A.HOST_OWN_REWRITE, A.HOST_FILE_WRITE,
                        A.HOST_DESTRUCTIVE, A.HOST_BOOT, A.HOST_SERVICE, A.HOST_DATA, A.HOST_NET_WRITE,
                        A.HOST_PROTECTED_READ, A.HOST_PROTECTED_WRITE, A.DEPENDENCY})

# a request cap per category (approvals asked per window), not one global brake: brain-assist reads `RATE` for the
# category of the request. The default is the old global value; the person may only choose among these steps.
RATE_DEFAULT = (6, 600)             # requests, seconds
RATE_STEPS = (6, 12, 24, 48)
RATE_FLOOR_CATEGORIES = frozenset(FLOOR)    # the dangerous ones keep the default cap: a loop must not flood the phone


def default_level(mode: str, category: str) -> str:
    """The system default, derived from `asklist` (the one table of the runner): allow, ask or deny."""
    v = A.verdict_default(mode, category)
    return {"auto": "allow", "ask": "ask", "block": "deny"}[v]


# ── the presets (SPEC §998.5): named starting points the person picks; their own overrides sit on top ───────────────────────
# `quiet` (the default, for everyone): the system defaults. In Semi-auto an administrator is asked for the floor, for a command no
# form of the allowlist recognises (`host_exec`, `host_unchecked`), and for four categories that are NOT on the floor but are the
# owner's call: `host_move` (an overwrite in a service folder = production data), `host_file_write` (a write outside the worktree
# with no `.bak`: authorized_keys, sudoers, sshd_config), `mcp_write` (personal data). Making them allow is one cell each in
# `QUIET_OVERRIDES`; it is a decision for the owner, not a default.
# `strict`: Semi-auto and Full-auto ask like Classic for everything that is not a read or the session's own work.
PRESETS = ("quiet", "strict")
STRICT_KEEPS_FREE = frozenset({A.HOST_OWN_REWRITE, A.MCP_CODE_WRITE, A.CHILD_AGENT})     # the session's own work, snapshotted or internal
PRESET_DEFAULT = "quiet"
QUIET_OVERRIDES: Dict[str, Dict[str, str]] = {}


def preset_overrides(name: str) -> Dict[str, Dict[str, str]]:
    """The overrides a preset stands for (data, derived from the system tables: nothing is written twice)."""
    if name == "quiet":
        return {m: dict(t) for m, t in QUIET_OVERRIDES.items()}
    if name == "strict":
        return {m: {c: "ask" for c in A.CATEGORIES
                    if default_level("classic", c) == "ask" and default_level(m, c) == "allow" and c not in NEVER_ASK_IN_AUTO and c not in STRICT_KEEPS_FREE}
                for m in ("semi_auto", "full_auto")}
    raise ValueError(f"approval policy: unknown preset {str(name)[:30]!r}")


def categories() -> List[str]:
    return list(A.CATEGORIES)


def defaults() -> Dict[str, Dict[str, str]]:
    return {m: {c: default_level(m, c) for c in A.CATEGORIES} for m in MODES}


def floor_of(mode: str, category: str, admin: bool = False) -> str:
    f = FLOOR_MODE.get((mode, category)) or FLOOR.get(category) or "allow"
    if not admin:
        g = FLOOR_NON_ADMIN.get(category)
        if g and RANK[g] > RANK[f]:
            f = g
        if mode in NON_ADMIN_AUTO_MODES and category not in NON_ADMIN_MAY_AUTO and RANK["ask"] > RANK[f]:
            f = "ask"                                   # fail closed: not on the allowlist = a tap
    return f


def validate(raw: Any) -> Dict[str, Dict[str, str]]:
    """The overrides as stored: only known modes, known categories and known levels, and only where they differ in the
    direction a person may choose (see `effective`). Raises ValueError on anything else (the route answers 422)."""
    if raw is None:
        return {}
    if not isinstance(raw, Mapping):
        raise ValueError("approval policy: an object {mode: {category: level}}")
    out: Dict[str, Dict[str, str]] = {}
    for mode, table in raw.items():
        if mode not in MODES:
            raise ValueError(f"approval policy: unknown mode {str(mode)[:30]!r}")
        if not isinstance(table, Mapping):
            raise ValueError("approval policy: a mode holds {category: level}")
        for cat, lvl in table.items():
            if cat not in A.CATEGORIES:
                raise ValueError(f"approval policy: unknown category {str(cat)[:40]!r}")
            if lvl not in LEVELS:
                raise ValueError("approval policy: a level is allow, ask or deny")
            out.setdefault(mode, {})[cat] = lvl
    return out


# the server categories whose floor holds EVEN for an administrator in Full-auto: reading what the denylist protects, sending
# data or publishing from the server, and destroying. A prompt-injected page must not be able to turn one tap at the start of a
# session into a tap-free read, exfiltration or deletion. The rest of `host_*` (exec, write, move, service, data, boot, ...) keeps
# the Full-auto opt-in. Data (shipped to the clients), not a branch in the code.
FULL_AUTO_ADMIN_FLOOR = frozenset({A.HOST_PROTECTED_READ, A.HOST_PROTECTED_WRITE, A.HOST_BOOT, A.HOST_NET_WRITE, A.HOST_DESTRUCTIVE})


def _exempt_from_floor(mode: str, category: str, admin: bool) -> bool:
    """The one place the floor does not bind: an ADMINISTRATOR in Full-auto (an explicit opt-in) on the server's own
    `host_*` categories, EXCEPT `FULL_AUTO_ADMIN_FLOOR`. Everyone else, every other mode and every other category are
    floored, defaults included."""
    return (admin and mode == "full_auto" and category.startswith("host_")
            and category not in FULL_AUTO_ADMIN_FLOOR)


def _floored(mode: str, category: str, lvl: str, admin: bool) -> str:
    if _exempt_from_floor(mode, category, admin):
        return lvl
    f = floor_of(mode, category, admin)
    return f if RANK[f] > RANK[lvl] else lvl


def effective_level(mode: str, category: str, overrides: Optional[Mapping[str, Mapping[str, str]]] = None,
                    admin: bool = False) -> str:
    """allow | ask | deny for this person, mode and category: the system default, the person's override (not below the
    default for the administrator-only categories, not raised on a read in the auto modes), and then ALWAYS the floor:
    the floor binds the defaults too (Full-auto's included), with or without a policy of the person."""
    base = default_level(mode, category)
    lvl = base
    ov = ((overrides or {}).get(mode) or {}).get(category)
    if ov in LEVELS and ov != base:
        if category in NEVER_ASK_IN_AUTO and mode in ("semi_auto", "full_auto"):
            pass                                        # a read never asks: no override raises it
        elif RANK[ov] < RANK[base] and category in ADMIN_ONLY and not admin:
            pass                                        # only an administrator makes the server's tools less strict
        else:
            lvl = ov
    return _floored(mode, category, lvl, admin)


def table(overrides: Optional[Mapping[str, Mapping[str, str]]] = None, admin: bool = False) -> Dict[str, Dict[str, str]]:
    return {m: {c: effective_level(m, c, overrides, admin) for c in A.CATEGORIES} for m in MODES}


def shipped() -> Dict[str, Any]:
    """What the clients show (and a test keeps equal to brain-assist's copy): defaults, floor, admin-only, steps."""
    return {"modes": list(MODES), "levels": list(LEVELS), "categories": list(A.CATEGORIES), "defaults": defaults(),
            "floor": {c: floor_of("classic", c) for c in FLOOR}, "floor_non_admin": dict(FLOOR_NON_ADMIN),
            "non_admin_may_auto": sorted(NON_ADMIN_MAY_AUTO), "non_admin_auto_modes": list(NON_ADMIN_AUTO_MODES),
            "allowlist_version": allowlist.VERSION, "floor_mode": {f"{m}:{c}": v for (m, c), v in FLOOR_MODE.items()},
            "full_auto_admin_floor": sorted(FULL_AUTO_ADMIN_FLOOR),
            "admin_only": sorted(ADMIN_ONLY), "never_ask_in_auto": sorted(NEVER_ASK_IN_AUTO),
            "rate": {"default": list(RATE_DEFAULT), "steps": list(RATE_STEPS), "fixed_for": sorted(RATE_FLOOR_CATEGORIES)},
            "presets": {n: preset_overrides(n) for n in PRESETS}, "preset_default": PRESET_DEFAULT}


@dataclass(frozen=True)
class Policy:
    overrides: Mapping[str, Mapping[str, str]] = field(default_factory=dict)
    admin: bool = False
    invalid: bool = False        # present in the session but not a valid policy: fail closed (`asklist.verdict` asks), never the defaults


NONE = Policy()                  # NO policy in the session (absent): the system defaults under the floor
INVALID = Policy(invalid=True)


def from_meta(meta: Optional[Mapping[str, Any]]) -> Policy:
    """The policy of a session (`meta.approval_policy`, set by brain-assist). ABSENT = the system defaults (and the floor).
    PRESENT but not valid in every part (not an object, an unknown key, a non-boolean `admin`, a bad override) = `INVALID`:
    the verdict asks for everything that is not a read, so a corrupt record never turns into a more permissive default."""
    if not isinstance(meta, Mapping) or "approval_policy" not in meta:
        return NONE
    raw = meta.get("approval_policy")
    if not isinstance(raw, Mapping) or set(raw) - {"overrides", "admin"}:
        return INVALID
    adm = raw.get("admin", False)
    if not isinstance(adm, bool) or ("overrides" in raw and not isinstance(raw["overrides"], Mapping)):
        return INVALID                    # an explicit null / list / string is not «no overrides»
    try:
        return Policy(validate(raw.get("overrides")), adm)
    except ValueError:
        return INVALID


_CURRENT: "contextvars.ContextVar[Optional[Policy]]" = contextvars.ContextVar("approval_policy", default=None)


def current() -> Policy:
    return _CURRENT.get() or NONE        # NONE is looked up now (a test may stand in for the policy of a session)


def use(p: Policy):
    return _CURRENT.set(p)


def restore(token) -> None:
    _CURRENT.reset(token)
