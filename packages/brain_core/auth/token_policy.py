# SPDX-License-Identifier: MPL-2.0
"""Token lifecycle policy (`TOKEN_POLICY_STRICT`, default off) and the report that says what it would change.

Strict mode, when on:

- a token with no `idle_days` (every token that predates migration 0037) idles out after the default idle period
  (`ERI_TOKEN_IDLE_DAYS`, 90) like a new one; the stack's own service tokens are exempt;
- a token of scope `all` needs an owner (`created_by`), and dies with that owner: a deactivated person's `all` tokens stop
  working (the row is kept, so reactivating the person brings them back);
- a non-administrator cannot mint a token that never expires or has no idle timeout.

Off (the default), nothing here changes a verdict. `report()` is the dry run: it lists, by NAME and last use, which tokens
strict mode would refuse, and never carries a hash, a prefix or a value.
"""
from __future__ import annotations

import os
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Mapping, Optional

from brain_core.scopes import ownership as _own

SERVICE_OWNER = "system"
_NAME_OK = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}")
_TRUE = ("1", "true", "yes", "on")


def strict(environ: Optional[Mapping[str, str]] = None) -> bool:
    env = os.environ if environ is None else environ
    return str(env.get("TOKEN_POLICY_STRICT", "")).strip().lower() in _TRUE


def idle_default_days(environ: Optional[Mapping[str, str]] = None) -> int:
    env = os.environ if environ is None else environ
    try:
        v = int(str(env.get("ERI_TOKEN_IDLE_DAYS", "")).strip() or 90)
    except ValueError:
        v = 90
    return min(max(v, 0), 36500)


def exempt_names(environ: Optional[Mapping[str, str]] = None) -> List[str]:
    """Names the policy never touches: the stack's own credentials (BRAIN_SERVICE_TOKEN_NAMES, default `internal-services`)
   , the read-only one and the assistant's own. Only plain names are kept (they are written into SQL)."""
    env = os.environ if environ is None else environ
    raw = str(env.get("BRAIN_SERVICE_TOKEN_NAMES") or "internal-services").split(",")
    names = [n.strip().lower() for n in raw] + ["internal-services-ro", "internal-assist"]
    return sorted({n for n in names if _NAME_OK.fullmatch(n)})


def sql_fragment(environ: Optional[Mapping[str, str]] = None) -> str:
    """The extra WHERE terms of strict mode for the 0037 lookup rung (columns name, user_scope, created_by, idle_days,
    last_used_at, created_at). Empty when strict mode is off, so every statement stays what it was."""
    if not strict(environ):
        return ""
    names = ", ".join("'%s'" % n for n in exempt_names(environ))
    days = idle_default_days(environ)
    idle = (f"COALESCE(last_used_at, created_at) + make_interval(days => COALESCE(idle_days, {days})) > now()"
            if days > 0 else
            "(idle_days IS NULL OR COALESCE(last_used_at, created_at) + make_interval(days => idle_days) > now())")
    return (f" AND (name IN ({names}) OR created_by = '{SERVICE_OWNER}' "
            f"OR ({idle} AND (user_scope <> 'all' OR COALESCE(created_by, '') <> '')))")


def owner_problem(name: str, scope: str, owner: str, reg: Mapping[str, Any],
                  environ: Optional[Mapping[str, str]] = None) -> str:
    """'' = fine, else why strict mode refuses this `all` token: `no_owner` or `owner_inactive`."""
    if (scope or "").strip().lower() != "all":
        return ""
    if (name or "").strip().lower() in exempt_names(environ) or (owner or "").strip().lower() == SERVICE_OWNER:
        return ""
    owner = (owner or "").strip().lower()
    if not owner:
        return "no_owner"
    return "" if _own.is_active(reg, owner) else "owner_inactive"


def report(rows: Iterable[Mapping[str, Any]], reg: Mapping[str, Any], *, now: Optional[datetime] = None,
           environ: Optional[Mapping[str, str]] = None) -> Dict[str, Any]:
    """Dry run. `rows`: dicts with name, user_scope, created_by, created_at, last_used_at, expires_at, idle_days (datetimes or
    None). Returns the tokens strict mode would refuse or that carry a risky setting, with reasons, by name only."""
    now = now or datetime.now(timezone.utc)
    days = idle_default_days(environ)
    exempt = set(exempt_names(environ))
    out: List[Dict[str, Any]] = []
    for r in rows:
        name = str(r.get("name") or "")
        if name.lower() in exempt or str(r.get("created_by") or "").lower() == SERVICE_OWNER:
            continue
        scope = str(r.get("user_scope") or "").strip().lower()
        problems: List[str] = []
        if r.get("expires_at") is None:
            problems.append("never_expires")
        idle = r.get("idle_days")
        last = r.get("last_used_at") or r.get("created_at")
        if not idle:
            problems.append("no_idle_timeout")
            if days > 0 and last is not None and last + timedelta(days=days) <= now:
                problems.append("would_idle_out")
        elif last is not None and last + timedelta(days=int(idle)) <= now:
            problems.append("idled_out")
        own = owner_problem(name, scope, str(r.get("created_by") or ""), reg, environ)
        if own:
            problems.append(own)
        if scope == "all":
            problems.append("scope_all")
        if problems:
            out.append({"name": name, "user_scope": scope, "created_by": str(r.get("created_by") or ""),
                        "last_used_at": last_iso(r.get("last_used_at")), "created_at": last_iso(r.get("created_at")),
                        "problems": problems})
    refused = [t for t in out if set(t["problems"]) & {"would_idle_out", "no_owner", "owner_inactive"}]
    return {"strict": strict(environ), "idle_days_default": days, "count": len(out),
            "would_be_refused": [t["name"] for t in refused], "tokens": out}


def last_iso(v: Any) -> Optional[str]:
    return v.isoformat() if hasattr(v, "isoformat") else (str(v) if v else None)
