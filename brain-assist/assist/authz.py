# SPDX-License-Identifier: MPL-2.0
"""Who is who: ONE authority for roles (harness review #5, SPEC §39.5).

Before this module seven different notions of "administrator" lived in the
code (registry `is_admin` with or without `all` tokens, `OPS_OWNERS`,
`MAIL_OWNERS`, `CODE_OWNERS`, `MODEL_PAID_USERS`, a channel's
`owner_user_id`...), each with its own fallback. Now every check asks here.

Source of truth: the USER REGISTRY of eri-brain-api (`/v1/users`, cached by
`brain.registry()`):

- primary user: the registry's `primary` (else the user flagged `is_primary`);
- administrator: an ACTIVE, human registry user with `is_admin`.

The environment is only a bootstrap:

- `BRAIN_DEFAULT_USER` names the primary user while the registry has not been
  read yet (cold start) or names none;
- `<FEATURE>_OWNERS` (`OPS_OWNERS`, `MAIL_OWNERS`, `MCP_OWNERS`,
  `HOME_OWNERS`, `CODE_OWNERS`, `MODEL_PAID_USERS`) is an explicit per-feature
  list; empty means "the primary user" (or nobody, for the features that are
  off unless configured: ERI Code, paid models).

A token with scope `all` (`Principal.unrestricted`) is a SERVICE, not a
person: it is never an administrator, never an owner, never an approver and
never gives anybody's consent. The few places where a service token may act
(reading install-wide diagnostics, home control for an integration) say so
explicitly with `is_service()` / `can_administer()`.

All functions are cheap: the sync ones read the registry cache only, the
async ones refresh it first (`brain.registry()`, cached 10 minutes).
"""
from __future__ import annotations

import os
from typing import Any, Dict, Optional, Sequence, Tuple
from . import instance as _inst


def _cached() -> Dict[str, Any]:
    try:
        from . import brain
        return brain._REG
    except Exception:  # noqa: BLE001 - never block on the cache
        return {}


def _users(reg: Optional[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    return ((reg if reg is not None else _cached()) or {}).get("users") or {}


def _csv(name: str) -> Tuple[str, ...]:
    return tuple(x.strip().lower() for x in (_inst.getenv(name) or "").split(",") if x.strip())


# ── people ──────────────────────────────────────────────────────────────────

def is_service(p: Any) -> bool:
    """A token with scope `all`: an integration, not a person."""
    return bool(getattr(p, "unrestricted", False))


def primary_user(reg: Optional[Dict[str, Any]] = None) -> str:
    """The installation's primary user: registry > `BRAIN_DEFAULT_USER` > ""."""
    r = reg if reg is not None else _cached()
    p = str((r or {}).get("primary") or "").strip().lower()
    if p:
        return p
    for uid, d in _users(r).items():
        if (d or {}).get("is_primary") and (d or {}).get("active", True) is not False:
            return str(uid).strip().lower()
    return (os.getenv("BRAIN_DEFAULT_USER") or "").strip().lower()


def is_admin_user(uid: str, reg: Optional[Dict[str, Any]] = None) -> bool:
    """`uid` is an active human administrator in the registry. Without the
    registry (cold cache, eri-brain-api down): no (fail-closed)."""
    d = _users(reg).get((uid or "").strip().lower()) or {}
    return bool(d.get("is_admin")) and d.get("active", True) is not False \
        and d.get("kind", "human") == "human"


async def is_admin(p: Any, reg: Optional[Dict[str, Any]] = None) -> bool:
    """The PERSON behind `p` is an administrator. Never a service token,
    never the principal of a shared conversation (that is the group)."""
    if p is None or is_service(p) or getattr(p, "speaker", ""):
        return False
    if reg is None:
        from . import brain
        reg = await brain.registry()
    return is_admin_user(p.user_id, reg)


async def can_administer(p: Any) -> bool:
    """Install-wide READ views (diagnostics of the sources): an administrator,
    or a service token. Never consent, never roles: use `is_admin` there."""
    return is_service(p) or await is_admin(p)


# ── owners of a feature ─────────────────────────────────────────────────────

def owners(*env_vars: str, default_primary: bool = True) -> Tuple[str, ...]:
    """The owners of a feature: the first non-empty list among `env_vars`
    (explicit configuration), else the primary user (or nobody when
    `default_primary` is False)."""
    for var in env_vars:
        got = _csv(var)
        if got:
            return got
    if not default_primary:
        return ()
    from . import owner
    return (owner.user_id(),)


def is_owner(who: Any, *env_vars: str, default_primary: bool = True) -> bool:
    """`who` (a user id, or a principal: its person) is an owner of the
    feature configured by `env_vars` (none = the installation's owner, i.e.
    the primary user). A service token is never an owner."""
    if who is None:
        return False
    if isinstance(who, str):
        uid = who
    else:
        if is_service(who):
            return False
        uid = getattr(who, "user_id", "")
    uid = (uid or "").strip().lower()
    return bool(uid) and uid in owners(*env_vars, default_primary=default_primary)


def env_owner_vars() -> Sequence[str]:
    """The per-feature lists, for diagnostics."""
    return ("OPS_OWNERS", "MAIL_OWNERS", "MCP_OWNERS", "HOME_OWNERS", "CODE_OWNERS",
            "MODEL_PAID_USERS", "LOCAL_MODEL_OWNERS")
