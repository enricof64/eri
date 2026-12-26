# SPDX-License-Identifier: MPL-2.0
"""The verdict on an MCP bearer token (`sbmcp_…`): ONE implementation for every service.

Until D0 of the data plane it was written twice: eri-brain-api's `/v1/mcp-tokens/verify`
(`tokens._verify_query`, which the MCP servers call over HTTP) and eri-rag-api's
`_verify_mcp`. The two had drifted: an unbound personal token was expanded with the group
fan-out in eri-rag-api and with the ownership rules (`readable_scopes`) in eri-brain-api, a
capture token accepted a work scope in one and not in the other, and an empty expansion was
"valid with no scope" in one and "invalid" in the other. eri-brain-api's reading is the one
the MCP servers already received, so it is the one kept (docs/dev/token-verdict.md).

    row = fetch_row(conn, hash_token(token), touch=False)     # SQL, with the old-schema fallbacks
    v = verdict(row, registry_snapshot, spaces_enabled=..., default_primary=...)

`verdict()` is pure: no database, no FastAPI, no clock except the optional `now` handed to the
space resolver. Caching, the concurrency cap and the 429 for floods stay in the services.
Its vectors are in shared/authz-golden/ (regenerated and checked in CI).
"""
from __future__ import annotations

import hashlib
from datetime import datetime
from typing import Any, Dict, List, Mapping, Optional, Sequence

from brain_core.auth import token_policy as _policy
from brain_core.scopes import ownership as _own
from brain_core.scopes import spaces as _sp

#: The answer for anything that is not a live token (unknown, expired, malformed, revoked by
#: deactivating its person or by leaving the space). Callers get a COPY.
INVALID: Dict[str, Any] = {"valid": False, "name": None, "user_scope": None}
SCOPE_ALL = "all"

_LIVE = "WHERE token_hash=%s AND (expires_at IS NULL OR expires_at > now())"
#: Migration 0037: a token with `idle_days` set dies when it has not been used for that many days (a token never used counts
#: from `created_at`). `idle_days IS NULL` (every token that existed before the migration, the services' own tokens) never idles.
_LIVE_IDLE = (_LIVE + " AND (idle_days IS NULL OR COALESCE(last_used_at, created_at) + make_interval(days => idle_days) > now())")

_COLS6 = "name, user_scope, space_id, created_by, project_id, capabilities"


def idle_check_enabled(environ=None) -> bool:
    """`ERI_TOKEN_IDLE_CHECK=0` is the break-glass switch: the idle predicate is left out of the lookup, so a token that
    idled out answers again (docs/operate/env/brain-api-and-core.md, "Token lifetime")."""
    import os
    return str((environ if environ is not None else os.environ).get("ERI_TOKEN_IDLE_CHECK", "1")).strip().lower() not in (
        "0", "false", "no", "off")


def _ladder(touch: bool, idle: bool) -> Sequence[str]:
    """Newest schema first: 0037 (idle_days, first_used_at), 0009 (project, capabilities), 0006 (space), then the original
    columns. `touch=True` also stamps last_used_at (eri-brain-api, the table's owner); the readers that are not the owner
    (eri-rag-api) only SELECT. The 0037 touch rung also stamps `first_used_at` and returns, as a 7th column, whether this
    was the first use (the service sends the owner one notification); the verdict ignores columns it does not know."""
    live = (_LIVE_IDLE + _policy.sql_fragment()) if idle else _LIVE      # strict policy (default off) adds nothing
    if touch:
        # one atomic statement: first_used_at and last_used_at both get this statement's now() on the first use only
        top = (
            "UPDATE mcp_tokens SET last_used_at=now(), first_used_at=COALESCE(first_used_at, now()) " + live
            + " RETURNING " + _COLS6 + ", (first_used_at = last_used_at)",
        )
        return top + (
            "UPDATE mcp_tokens SET last_used_at=now() " + _LIVE + " RETURNING " + _COLS6,
            "UPDATE mcp_tokens SET last_used_at=now() " + _LIVE + " RETURNING name, user_scope, space_id, created_by",
            "UPDATE mcp_tokens SET last_used_at=now() " + _LIVE + " RETURNING name, user_scope",
        )
    top = ("SELECT " + _COLS6 + " FROM mcp_tokens " + live,)
    return top + (
        "SELECT " + _COLS6 + " FROM mcp_tokens " + _LIVE,
        "SELECT name, user_scope, space_id, created_by FROM mcp_tokens " + _LIVE,
        "SELECT name, user_scope FROM mcp_tokens " + _LIVE,
    )


# The statement lists as they were before 0037 plus the new top rung, with the idle check on (the default).
TOUCH_SQL: Sequence[str] = _ladder(True, True)
READ_SQL: Sequence[str] = _ladder(False, True)


def hash_token(token: Optional[str]) -> str:
    """How a token is stored: SHA-256 hex of its UTF-8 bytes (a non-ASCII token hashes, it never raises)."""
    return hashlib.sha256((token or "").encode()).hexdigest()


def invalid() -> Dict[str, Any]:
    return dict(INVALID)


def fetch_row(conn, token_hash: str, *, touch: bool) -> Optional[tuple]:
    """The token's row (name, user_scope[, space_id, created_by[, project_id, capabilities[, first_use]]]) or None.
    `first_use` (touch only, schema 0037) is True when this call is the token's first use.

    Tries the newest column list first and falls back, statement by statement, on a database
    without 0009 / 0006 (any error rolls back and tries the next; the last one raises). Does not
    commit: a caller with `touch=True` commits (eri-brain-api runs it under `with conn`)."""
    statements = _ladder(touch, idle_check_enabled())
    cur = conn.cursor()
    try:
        for i, sql in enumerate(statements):
            try:
                cur.execute(sql, (token_hash,))
                return cur.fetchone()
            except Exception:
                if i == len(statements) - 1:
                    raise
                conn.rollback()
        return None
    finally:
        try:
            cur.close()
        except Exception:
            pass


def _col(row: Sequence[Any], i: int) -> Any:
    return row[i] if len(row) > i else None


def _parts(scope: str) -> List[str]:
    return [p.strip().lower() for p in scope.split("+") if p.strip()]


def verdict(row: Optional[Sequence[Any]], reg: Mapping[str, Any], *, spaces_enabled: bool,
            default_primary: str = "", now: Optional[datetime] = None) -> Dict[str, Any]:
    """The verdict for a token row against a registry snapshot.

    `reg` is the registry snapshot (users, grants, primary, spaces...) the services already keep.
    `default_primary` is who an `all` token speaks for when the snapshot names no primary person.
    Returns {"valid": True, name, user_scope, allowed_scopes, primary, ...} or a copy of INVALID.
    """
    scope = ((_col(row, 1) if row else "") or "").strip().lower()
    if not row or not scope:
        return invalid()           # empty scope = malformed data, not a grant
    name = row[0]
    caps_raw = _col(row, 5)
    space_id = (_col(row, 2) or "").strip()
    if space_id:
        # Bound to a work space: the scopes are decided by membership NOW (whoever left the
        # space lost its tokens), the person who issued it acts.
        owner = (_col(row, 3) or "").strip().lower()
        project_id = (_col(row, 4) or "").strip()
        caps = list(caps_raw) if caps_raw is not None else None
        try:
            active = _sp.resolve_active_space(reg, person=owner, bound=space_id, enabled=spaces_enabled,
                                              bound_project=project_id, now=now)
        except _sp.SpaceError:
            active = None
        if active is None or not active.readable or not _own.is_active(reg, owner):
            return invalid()
        return {"valid": True, "name": name, "user_scope": scope,
                **({"project_id": project_id} if project_id else {}),
                **({"capabilities": sorted(caps)} if caps is not None else {}),
                "space_id": space_id, "created_by": owner,
                "allowed_scopes": list(active.readable),
                "writable_scopes": [w for w in active.writable if w in active.readable],
                "primary": owner, "person": owner}
    ub_caps = {"capabilities": sorted(caps_raw)} if caps_raw is not None else {}
    if "code.capture" in (ub_caps.get("capabilities") or []):
        # SPEC §810: a capture token is its own person and nothing else (no group, no agent scope,
        # no reader grant). An unknown, deactivated or work-space scope has no token.
        one = _parts(scope)[:1]
        if scope == SCOPE_ALL or not one or not _known_person(reg, one[0]):
            return invalid()
        return {"valid": True, "name": name, "user_scope": one[0], "allowed_scopes": one,
                "writable_scopes": one, "primary": one[0], "person": one[0], **ub_caps}
    if scope == SCOPE_ALL:
        if _policy.strict() and _policy.owner_problem(str(name or ""), scope, str(_col(row, 3) or ""), reg):
            return invalid()        # TOKEN_POLICY_STRICT: an `all` token needs an active owner (docs/operate/token-policy.md)
        # the installation's service / owner credential: its person is the registry primary
        return {"valid": True, "name": name, "user_scope": scope, "allowed_scopes": ["all"],
                "primary": str(reg.get("primary") or "") or default_primary, **ub_caps}
    # A token speaks for the person in the first part of its scope (an agent scope acts as its
    # owner). That person deactivated after the token was issued: the token is dead, even if the
    # other parts would still hand out a shared group (`bob+family` -> `family`).
    person = _own.token_person(reg, next(iter(_parts(scope)), ""))
    if not person:
        return invalid()
    allowed: List[str] = []
    writable: List[str] = []
    for part in scope.split("+"):
        p = part.strip().lower()
        for s in _own.readable_scopes(reg, p):       # self, groups, owned agents, reader grants
            if s and s not in allowed:
                allowed.append(s)
        for s in _own.writable_scopes(reg, p):       # never through a reader grant
            if s and s not in writable:
                writable.append(s)
    if not allowed:
        return invalid()
    return {"valid": True, "name": name, "user_scope": scope, "allowed_scopes": allowed,
            "primary": person, "person": person,
            "writable_scopes": [w for w in writable if w in allowed], **ub_caps}


def _known_person(reg: Mapping[str, Any], uid: str) -> bool:
    """An active registry row that a request may name (work scopes and their agents are reached
    only through their space): eri-brain-api's `known_users()`."""
    return _own.is_active(reg, uid) and not _own.is_space_scope(reg, uid)
