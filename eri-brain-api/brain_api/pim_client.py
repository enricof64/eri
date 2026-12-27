# SPDX-License-Identifier: MPL-2.0
"""The way to eri-pim: `/v1/crm` and `/v1/calendar` as thin adapters.

Two flags, one per domain, both OFF by default: `CRM_BACKEND` and `CALENDAR_BACKEND` (`external` | `pim`). With `pim` a
route (and every in-process caller that used to read the external service: `/v1/ask`, `/v1/today`, the timeline, the
proposals) asks eri-pim instead; the route keeps what it always did first (authentication and `_guard_service`, so the
403 text and `X-Error-Code` of a refused scope are the ones consumers know) and then hands the call over with the
`user_id` it resolved. The answer is passed through: its JSON, its status and its `X-Error-Code`.

Rollback is the flag, per domain: set it back to `external` and the next request goes to the old service. Nothing is written
twice (a request goes to exactly one backend), and nothing falls back silently: if eri-pim is down the call says so (502),
because a fallback would read, or write, a store that is no longer the one of record.

The actor travels signed (`brain_core.auth.actorsig`, secret `ERI_PIM_ACTOR_SECRET`), which is the only way eri-pim accepts
a caller.
"""
from __future__ import annotations

import json
import logging
import os
import time
import uuid
from typing import Any, Dict, Optional
from urllib.parse import quote

import httpx
from fastapi import HTTPException

from brain_core.auth import actorsig

_FLAGS = {"crm": "CRM_BACKEND", "calendar": "CALENDAR_BACKEND"}
_TIMEOUT = 30.0


def on(domain: str) -> bool:
    """Is `domain` ("crm" | "calendar") served by eri-pim? Read at every call, so the flag is a rollback and not a restart."""
    return os.getenv(_FLAGS[domain], "external").strip().lower() == "pim"


def system_actor() -> Any:
    """The credential between containers, for the calls only the service may make (erase, export, retention): scope `all`,
    never an administrator, `service` true. The call that uses it has already been authorised by the route that made it."""
    from brain_core.auth.actor import SCOPE_ALL, VIA_SERVICE_TOKEN, Actor

    from .identity import registry
    return Actor(user_id=registry().get("primary") or "enrico", is_admin=False, via=VIA_SERVICE_TOKEN, email="",
                 scopes=[SCOPE_ALL], service=True)


def configured() -> bool:
    """Is the Brain able to talk to eri-pim at all (the shared secret is set)?"""
    return bool(os.getenv("ERI_PIM_ACTOR_SECRET", ""))


def seg(value: Any) -> str:
    """One path segment, encoded: a UID may hold a space, an `@` or a slash."""
    return quote(str(value), safe="")


def _secret_from(name: str) -> str:
    v = os.getenv(name, "").strip()
    if v:
        return v
    f = os.getenv(name + "_FILE", "").strip()
    if f:
        try:
            with open(f, encoding="utf-8") as fh:
                return fh.read().strip()
        except OSError:
            return ""
    return ""


def is_admin_path(path: str) -> bool:
    """The routes eri-pim verifies with its administrative secret (erase, forget, export)."""
    return path.startswith("/v1/pim/admin/") or path == "/v1/pim/export.zip"


_warned_admin = False


def signing_secret(path: str) -> str:
    """The secret a call to `path` is signed with: ERI_PIM_ADMIN_SECRET(_FILE) for the administrative routes when set, else the
    ordinary one (with a one-time warning). Only this module reads the admin secret: the assistant's task client never does."""
    global _warned_admin
    if is_admin_path(path):
        admin = _secret_from("ERI_PIM_ADMIN_SECRET")
        if admin:
            return admin
        if not _warned_admin:
            _warned_admin = True
            logging.getLogger("brain.pim").warning("ERI_PIM_ADMIN_SECRET is not set: administrative calls to eri-pim are signed with "
                                                   "the ordinary secret")
    return os.getenv("ERI_PIM_ACTOR_SECRET", "")


def _request(act: Any, method: str, path: str, params: Optional[Dict[str, Any]], body: Optional[Dict[str, Any]]):
    secret = signing_secret(path)
    if not secret:
        raise HTTPException(503, "eri-pim is selected but ERI_PIM_ACTOR_SECRET is not set")
    base = os.getenv("ERI_PIM_URL", "http://eri-pim:8800").rstrip("/")
    clean = {k: v for k, v in (params or {}).items() if v is not None and v != ""}
    url = httpx.URL(base + path, params=clean or None)
    raw_path = url.raw_path.split(b"?", 1)[0].decode("ascii")
    headers = dict(actorsig.headers_for(secret, method, raw_path, uuid.uuid4().hex, act, int(time.time())))
    content = None
    if body is not None:
        content = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        headers["Content-Type"] = "application/json"
    return url, headers, content


def _answer(r: httpx.Response) -> Any:
    if r.status_code >= 400:
        try:
            detail = r.json().get("detail", r.text[:300])
        except Exception:  # noqa: BLE001 - an error body that is not JSON is still an error
            detail = r.text[:300]
        code = r.headers.get("X-Error-Code")
        if detail in ("pim.actor_required", "pim.disabled"):
            # a secret that does not match, a clock that drifted, a service whose flag is off: a fault of the setup, which a
            # consumer must not read as "no rights" or "not found"
            raise HTTPException(503, f"eri-pim refused the call ({detail}): check ERI_PIM_ACTOR_SECRET, the clocks and the pim.enabled flag")
        raise HTTPException(r.status_code, detail, headers={"X-Error-Code": code} if code else None)
    return r.json() if r.content else None


def _unreachable(e: Exception) -> HTTPException:
    return HTTPException(502, f"eri-pim unreachable ({type(e).__name__})")


def call_sync(act: Any, method: str, path: str, *, params: Optional[Dict[str, Any]] = None,
              body: Optional[Dict[str, Any]] = None) -> Any:
    url, headers, content = _request(act, method, path, params, body)
    try:
        r = httpx.request(method, url, headers=headers, content=content, timeout=_TIMEOUT)
    except httpx.HTTPError as e:
        raise _unreachable(e) from e
    return _answer(r)


def call_bytes_sync(act: Any, method: str, path: str, *, params: Optional[Dict[str, Any]] = None,
                    body: Optional[Dict[str, Any]] = None) -> bytes:
    """Like `call_sync`, for an answer that is a file (the export zip) rather than JSON."""
    url, headers, content = _request(act, method, path, params, body)
    try:
        r = httpx.request(method, url, headers=headers, content=content, timeout=120.0)
    except httpx.HTTPError as e:
        raise _unreachable(e) from e
    if r.status_code >= 400:
        _answer(r)
    return r.content


async def call(act: Any, method: str, path: str, *, params: Optional[Dict[str, Any]] = None,
               body: Optional[Dict[str, Any]] = None) -> Any:
    url, headers, content = _request(act, method, path, params, body)
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT) as c:
            r = await c.request(method, url, headers=headers, content=content)
    except httpx.HTTPError as e:
        raise _unreachable(e) from e
    return _answer(r)
