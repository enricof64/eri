# SPDX-License-Identifier: MPL-2.0
"""Phones that may ask for server actions and approve them (2026-10-08).

Until now the two lists lived only in the environment:

- `OPS_TOKENS`           token names allowed to use `stato_server` /
                         `azione_server` (empty = every non-`all` token of an
                         `OPS_OWNERS` person);
- `OPS_APPROVER_TOKENS`  token names allowed to press «Approva» / «Nega»
                         (server actions, MCP write tools, ERI Code).

Changing them meant editing the compose file. Now each person can manage their
own phones from the dashboard («Collega l'app» → «Telefoni collegati»). The
environment stays as a read-only baseline ("from configuration"): the
effective list is env ∪ this store, and nothing here can remove an env entry.

Who can change the store, and why it is narrow:
- ONLY a trusted-proxy identity (the dashboard behind OIDC, principal
  `web:<user>`), never a bearer token. An agent holding one of the person's
  tokens (another agent, Open WebUI, a prompt-injected model) must not be able to
  promote ITSELF to approver — that would turn the phone approval into a
  formality. Token names cannot contain ':', so `web:` cannot be forged.
- a person changes only THEIR OWN tokens: the token must belong to them in
  eri-brain-api (`GET /v1/mcp-tokens/owned/{user}`: created by them, or an
  `app-<user>-…` token scoped to them). An administrator of the registry may
  change anyone's.
- each row records its owner and the eri-brain-api token id: the checks also
  compare the owner with the caller's profile, so a token of another person
  with the same name never inherits the role; a revoked token is pruned when
  the list is read (and the dashboard removes it right after revoking).

Store: sqlite at `OPS_DEVICES_STORE` (default `/data/ops_devices.sqlite`).
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import sqlite3
import time
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel

from . import brain, notify
from .auth import Principal, require_principal
from .errors import ApiError

log = logging.getLogger("brain-assist.ops_devices")

ROLES = ("request", "approve")
ENV_OF = {"request": "OPS_TOKENS", "approve": "OPS_APPROVER_TOKENS"}
NAME_RX = re.compile(r"^[a-z0-9][a-z0-9._-]{1,63}$")

_SCHEMA = """CREATE TABLE IF NOT EXISTS ops_devices (
  token_name TEXT PRIMARY KEY, user_id TEXT NOT NULL, token_id INTEGER,
  can_request INTEGER NOT NULL DEFAULT 0, can_approve INTEGER NOT NULL DEFAULT 0,
  updated REAL NOT NULL, updated_by TEXT)"""


def _csv(name: str) -> Tuple[str, ...]:
    return tuple(x.strip().lower() for x in os.getenv(name, "").split(",") if x.strip())


def env_names(role: str) -> Tuple[str, ...]:
    return _csv(ENV_OF[role])


def _path() -> str:
    return os.getenv("OPS_DEVICES_STORE", "/data/ops_devices.sqlite")


def _db() -> sqlite3.Connection:
    path = _path()
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    c = sqlite3.connect(path, timeout=5)
    c.row_factory = sqlite3.Row
    c.execute(_SCHEMA)
    return c


def _rows(sql: str, args: tuple = ()) -> List[Dict[str, Any]]:
    try:
        with _db() as c:
            return [dict(r) for r in c.execute(sql, args).fetchall()]
    except sqlite3.Error:
        # Fail-closed for the stored part: the env baseline keeps working.
        log.exception("ops_devices: store unreadable")
        return []


def _write(sql: str, args: tuple = ()) -> int:
    with _db() as c:
        return c.execute(sql, args).rowcount


def _col(role: str) -> str:
    if role not in ROLES:
        raise ValueError(role)
    return "can_" + role


# ── checks (used by tools/ops.py and approvals.py) ──────────────────────────

def stored_names(role: str) -> Tuple[str, ...]:
    """Token names with `role` in the store (any owner)."""
    return tuple(r["token_name"] for r in _rows(f"SELECT token_name FROM ops_devices WHERE {_col(role)}=1"))


def names(role: str) -> Tuple[str, ...]:
    """Effective list: environment ∪ store."""
    out = list(env_names(role))
    out += [n for n in stored_names(role) if n not in out]
    return tuple(out)


def has(p: Optional[Principal], role: str) -> bool:
    """Is this principal's token in the effective list for `role`?

    Env names match by name (as before). Stored names also need the row's
    owner to be the principal's profile."""
    if p is None:
        return False
    name = (p.token_name or "").strip().lower()
    if not name:
        return False
    if name in env_names(role):
        return True
    return bool(_rows(f"SELECT 1 FROM ops_devices WHERE token_name=? AND user_id=? AND {_col(role)}=1",
                      (name, p.user_id)))


def forget(token_name: str) -> bool:
    """Drop a token from both lists (e.g. it was revoked)."""
    return _write("DELETE FROM ops_devices WHERE token_name=?", ((token_name or "").strip().lower(),)) > 0


# ── who may manage ──────────────────────────────────────────────────────────

def _is_web(p: Principal) -> bool:
    return not p.unrestricted and p.token_name == f"web:{p.user_id}"


async def _is_admin(p: Principal) -> bool:
    from . import authz
    return await authz.is_admin(p)


async def _target(p: Principal, user_id: Optional[str]) -> str:
    if not _is_web(p):
        raise ApiError(403, "ops_devices.web_only",
                       "phone roles can only be changed from the dashboard, not with a token")
    uid = (user_id or "").strip().lower() or p.user_id
    if uid != p.user_id and not await _is_admin(p):
        raise ApiError(403, "ops_devices.not_yours", "you can only manage your own phones")
    return uid


async def owned_tokens(uid: str) -> Dict[str, Dict[str, Any]]:
    """The person's tokens in eri-brain-api, by name (no secrets: names and ids)."""
    d = await brain._req("GET", brain._m(f"/v1/mcp-tokens/owned/{uid}"), timeout=5)
    out: Dict[str, Dict[str, Any]] = {}
    for t in (d or {}).get("tokens") or []:
        n = str(t.get("name") or "").strip().lower()
        if n:
            out[n] = t
    return out


def _owners() -> Tuple[str, ...]:
    from . import authz
    return authz.owners("OPS_OWNERS")


# ── alerts if no approver ───────────────────────────────────────────────────

_WARNED: Dict[str, str] = {}  # user_id -> date_warned (YYYY-MM-DD)


_TASKS: "set[asyncio.Task]" = set()


def _schedule_warning(uid: str, reason: str) -> None:
    """`warn_if_no_approver` from sync code (no running loop: only a log)."""
    try:
        t = asyncio.get_running_loop().create_task(warn_if_no_approver(uid, reason))
    except RuntimeError:
        if uid in _owners() and not approvers(uid):
            log.warning("ops_devices: no approvers left for owner %s (%s)", uid, reason)
        return
    _TASKS.add(t)
    t.add_done_callback(_TASKS.discard)


def reset_warnings() -> None:
    """Clear warning cache (tests only)."""
    _WARNED.clear()


def approvers(uid: str) -> Tuple[str, ...]:
    """Token names that can approve actions for user `uid` (env + stored, by user)."""
    stored = tuple(r["token_name"] for r in _rows(
        "SELECT token_name FROM ops_devices WHERE user_id=? AND can_approve=1",
        (uid,)))
    env = env_names("approve")
    return env + tuple(n for n in stored if n not in env)


async def warn_if_no_approver(uid: str, reason: str) -> None:
    """Warns if `uid` (owner) has lost their only approver.

    Once a day per user, does not raise, runs in the background (2026-10-25).
    """
    if uid not in _owners():
        return
    if not approvers(uid):
        today = time.strftime("%Y-%m-%d")
        if _WARNED.get(uid) == today:
            return
        _WARNED[uid] = today
        log.warning("ops_devices: owner %s has no approver phone left (%s)", uid, reason)
        try:
            await notify.notify(uid, {
                "title": "Nessun telefono può approvare",
                "body": ("Le azioni che modificano dati resteranno bloccate finché non scegli di "
                         "nuovo il telefono approvatore nella dashboard (Impostazioni › Telefoni). "
                         f"Motivo: {reason}."),
            }, category="alert", source="ops_devices")
        except Exception:  # noqa: BLE001
            log.exception("warn_if_no_approver: notifica fallita per %s", uid)


def _prune(uid: str, owned: Dict[str, Dict[str, Any]]) -> bool:
    """Rows of `uid` whose token no longer exists (or was re-created).

    Returns True if any rows were removed (2026-10-25).
    """
    removed = False
    for r in _rows("SELECT token_name, token_id FROM ops_devices WHERE user_id=?", (uid,)):
        t = owned.get(r["token_name"])
        if t is None or (r["token_id"] is not None and t.get("id") is not None
                         and int(t["id"]) != int(r["token_id"])):
            forget(r["token_name"])
            log.info("ops_devices: %s removed (token revoked)", r["token_name"])
            removed = True
    if removed:
        # Warns if the user is an owner with no approvers left (2026-10-25)
        _schedule_warning(uid, "token revocato")
    return removed


def _view(uid: str, owned: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    stored = {r["token_name"]: r for r in _rows("SELECT * FROM ops_devices WHERE user_id=?", (uid,))}
    env = {role: env_names(role) for role in ROLES}
    devices = []
    for name in sorted(set(owned) | set(stored)):
        row = stored.get(name) or {}
        item: Dict[str, Any] = {"name": name, "id": (owned.get(name) or {}).get("id")}
        for role in ROLES:
            in_env = name in env[role]
            item[role] = in_env or bool(row.get(_col(role)))
            item[f"{role}_source"] = "env" if in_env else ("ui" if row.get(_col(role)) else None)
        devices.append(item)
    is_owner = uid in _owners()
    out = {
        "user_id": uid,
        "can_request_ops": is_owner,
        # Empty effective request list = every token of the owner may ask
        # (the historical default of OPS_TOKENS). The UI says so.
        "request_open": not names("request"),
        "devices": devices,
    }
    # Warns the dashboard if an owner has lost their approver (2026-10-25)
    if is_owner:
        out["no_approver"] = not bool(approvers(uid))
    return out


# ── API (dashboard, through /assist/v1/ops-devices) ─────────────────────────

router = APIRouter(prefix="/v1/ops-devices")


class DeviceIn(BaseModel):
    request: Optional[bool] = None
    approve: Optional[bool] = None


@router.get("")
async def list_devices(user_id: Optional[str] = Query(None), p: Principal = Depends(require_principal)):
    uid = await _target(p, user_id)
    owned = await owned_tokens(uid)
    _prune(uid, owned)
    return _view(uid, owned)


@router.put("/{name}")
async def put_device(name: str, req: DeviceIn, user_id: Optional[str] = Query(None),
                     p: Principal = Depends(require_principal)):
    uid = await _target(p, user_id)
    name = (name or "").strip().lower()
    if not NAME_RX.match(name):
        raise ApiError(422, "ops_devices.name", "invalid token name")
    owned = await owned_tokens(uid)
    tok = owned.get(name)
    if tok is None:
        # Not theirs, or does not exist: same answer, no hint.
        raise ApiError(404, "ops_devices.not_found", "no such token among your phones")
    if str(tok.get("user_scope") or "").strip().lower() in ("", "all"):
        raise ApiError(422, "ops_devices.all_scope",
                       "a token scoped to all users cannot be a phone of a person")
    if req.request and uid not in _owners():
        raise ApiError(403, "ops_devices.not_owner", "server actions are reserved to the server owners")
    if uid != p.user_id and uid in _owners() and any(getattr(req, r) for r in ROLES):
        # Harness review #5: a phone of a server owner approves SERVER actions.
        # Another administrator may take a role away (revoke), never grant one:
        # only the owner themself makes a phone of theirs an approver/requester.
        raise ApiError(403, "ops_devices.owner_self_only",
                       "only the server owner can give a role to one of their phones")
    for role in ROLES:
        if getattr(req, role) is False and name in env_names(role):
            raise ApiError(409, "ops_devices.from_env",
                           "this phone is set in the server configuration and cannot be removed here")
    cur = (_rows("SELECT * FROM ops_devices WHERE token_name=?", (name,)) or [{}])[0]
    if cur and cur.get("user_id") != uid:
        # A stale row of another person under the same name: replace it.
        cur = {}
    vals = {role: (getattr(req, role) if getattr(req, role) is not None else bool(cur.get(_col(role))))
            for role in ROLES}
    # Check if approve role is being removed (2026-10-25)
    had_approve = bool(cur.get("can_approve"))
    will_have_approve = vals["approve"]
    if not any(vals.values()):
        forget(name)
    else:
        _write("INSERT INTO ops_devices (token_name, user_id, token_id, can_request, can_approve, updated,"
               " updated_by) VALUES (?,?,?,?,?,?,?) ON CONFLICT(token_name) DO UPDATE SET"
               " user_id=excluded.user_id, token_id=excluded.token_id, can_request=excluded.can_request,"
               " can_approve=excluded.can_approve, updated=excluded.updated, updated_by=excluded.updated_by",
               (name, uid, tok.get("id"), int(vals["request"]), int(vals["approve"]), time.time(),
                p.user_id))
    log.info("ops_devices: %s of %s -> request=%s approve=%s (by %s)", name, uid,
             vals["request"], vals["approve"], p.user_id)
    # Warn if approve role was removed and user is now without approvers
    if had_approve and not will_have_approve:
        _schedule_warning(uid, "telefono approvatore rimosso")
    _prune(uid, owned)
    return _view(uid, owned)


@router.delete("/{name}")
async def delete_device(name: str, user_id: Optional[str] = Query(None),
                        p: Principal = Depends(require_principal)):
    """Called by the dashboard right after revoking the token in eri-brain-api.
    Removes only the stored roles; env entries stay (configuration)."""
    uid = await _target(p, user_id)
    name = (name or "").strip().lower()
    # Check if this device had approve role before deletion
    had_approve = bool((_rows("SELECT can_approve FROM ops_devices WHERE token_name=? AND user_id=?",
                              (name, uid)) or [{}])[0].get("can_approve"))
    n = _write("DELETE FROM ops_devices WHERE token_name=? AND user_id=?", (name, uid))
    # Warn if approve role was removed and user is now without approvers
    if n > 0 and had_approve:
        _schedule_warning(uid, "telefono approvatore cancellato")
    return {"removed": n > 0, "name": name}
