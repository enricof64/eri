# SPDX-License-Identifier: MPL-2.0
"""Tracker webhooks, optional (SPEC §70, design work-phase2 §6.3).

Polling is the default and keeps working without any of this. An install that
can expose ONE public path (``TICKETS_WEBHOOKS_ENABLED=1`` and
``TICKETS_WEBHOOK_BASE_URL``, see ``docs/deploy/tracker-webhooks.md``) may add
a webhook per tracker; GitHub then calls ``POST /hooks/github/{hook_id}``.

That path is served by a **separate listener** (:data:`hooks_app`, port
``TICKETS_WEBHOOK_PORT``, default 8001 in the container) that has nothing
else: no API, no docs, no health — every other path is 404. The public proxy
points at that port only, never at brain-assist's API port, so a proxy rule
that is too wide still reaches nothing but this handler.

The delivery is a **trigger only**: it is authenticated (HMAC-SHA256 of the
raw body with the hook's own secret, ``hmac.compare_digest``), bounded
(1 MiB), deduplicated (``X-GitHub-Delivery``, kept 7 days in eri-brain-api),
rate-limited per hook, checked against the tracker's repository — and then
the worker re-reads the tracker through the API at once. Nothing in a
payload is ever written. While deliveries arrive, polling slows to a
reconcile every 30 minutes.

The secret is stored encrypted (``MCP_SECRET_KEY``), shown once when GitHub
cannot be configured through the API, never returned again.
"""
from __future__ import annotations

import asyncio
import contextlib
import hashlib
import hmac
import logging
import os
import secrets
import sqlite3
import threading
import time
from collections import deque
from typing import Any, Deque, Dict, Optional

from fastapi import APIRouter, FastAPI, Request
from fastapi.responses import Response

from ...mcp_client import crypto

HOOK_RE_PATTERN = r"[A-Za-z0-9_-]{16,64}"
MAX_BODY = 1024 * 1024
EVENTS = ("issues", "issue_comment", "label", "pull_request")
RATE_PER_MIN = 120
ACTIVE_S = 2 * 3600            # deliveries this recent → polling becomes a reconcile
RECONCILE_S = 1800.0

router = APIRouter()
_lock = threading.Lock()
_RATE: Dict[str, Deque[float]] = {}


def _truthy(name: str) -> bool:
    return os.getenv(name, "0").strip().lower() in ("1", "true", "yes", "on")


def base_url() -> str:
    u = os.getenv("TICKETS_WEBHOOK_BASE_URL", "").strip().rstrip("/")
    return u if u.startswith("https://") else ""


def enabled() -> bool:
    from . import engine
    return engine.enabled() and _truthy("TICKETS_WEBHOOKS_ENABLED") and bool(base_url())


def url_for(hook_id: str) -> str:
    return f"{base_url()}/hooks/github/{hook_id}"


# ── store ────────────────────────────────────────────────────────────────────

def _path() -> str:
    explicit = os.getenv("TICKET_HOOKS_STORE", "").strip()
    if explicit:
        return explicit
    hist = os.getenv("CHAT_HISTORY_STORE", "/data/history.sqlite")
    if hist.startswith("sqlite:///"):
        hist = hist[len("sqlite:///"):]
    return os.path.join(os.path.dirname(hist) or ".", "ticket_hooks.sqlite")


def _db() -> sqlite3.Connection:
    c = sqlite3.connect(_path(), timeout=5)
    c.row_factory = sqlite3.Row
    c.execute("CREATE TABLE IF NOT EXISTS hooks (hook_id TEXT PRIMARY KEY, space_id TEXT NOT NULL, "
              "project_id TEXT NOT NULL, ref TEXT NOT NULL, secret_enc TEXT NOT NULL, remote_hook_id TEXT, "
              "created_by TEXT, created REAL, last_delivery REAL, deliveries INTEGER NOT NULL DEFAULT 0, "
              "last_event TEXT, UNIQUE (project_id, ref))")
    return c


def _q(sql: str, args: tuple = ()) -> list:
    with _lock:
        c = _db()
        try:
            with c:
                return [dict(r) for r in c.execute(sql, args).fetchall()]
        finally:
            c.close()


def get(hook_id: str) -> Optional[Dict[str, Any]]:
    r = _q("SELECT * FROM hooks WHERE hook_id=?", (hook_id,))
    return r[0] if r else None


def for_tracker(project_id: str, ref: str) -> Optional[Dict[str, Any]]:
    r = _q("SELECT * FROM hooks WHERE project_id=? AND ref=?", (project_id, ref))
    return r[0] if r else None


def create(space_id: str, project_id: str, ref: str, who: str) -> Dict[str, Any]:
    """A new hook (replacing the tracker's previous one). Returns the row
    with the clear `secret` — the only time it exists outside the store."""
    hook_id = secrets.token_urlsafe(24)
    secret = secrets.token_hex(32)
    _q("DELETE FROM hooks WHERE project_id=? AND ref=?", (project_id, ref))
    _q("INSERT INTO hooks (hook_id, space_id, project_id, ref, secret_enc, created_by, created) "
       "VALUES (?,?,?,?,?,?,?)", (hook_id, space_id, project_id, ref, crypto.encrypt(secret), who, time.time()))
    return {**(get(hook_id) or {}), "secret": secret}


def set_remote(hook_id: str, remote_id: Optional[str]) -> None:
    _q("UPDATE hooks SET remote_hook_id=? WHERE hook_id=?", (remote_id, hook_id))


def delete(hook_id: str) -> None:
    _q("DELETE FROM hooks WHERE hook_id=?", (hook_id,))


def secret_of(row: Dict[str, Any]) -> bytes:
    return (crypto.decrypt(row.get("secret_enc")) or "").encode()


def touch(hook_id: str, event: str) -> None:
    _q("UPDATE hooks SET last_delivery=?, deliveries=deliveries+1, last_event=? WHERE hook_id=?",
       (time.time(), event[:40], hook_id))


def interval(project_id: str, ref: str, default: float) -> float:
    """Polling interval of a tracker: a reconcile while its hook delivers."""
    if not enabled():
        return default
    h = for_tracker(project_id, ref)
    if h and h.get("last_delivery") and time.time() - float(h["last_delivery"]) < ACTIVE_S:
        return max(default, RECONCILE_S)
    return default


def public(row: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    if not row:
        return {"configured": False}
    return {"configured": True, "url": url_for(row["hook_id"]), "installed": bool(row.get("remote_hook_id")),
            "deliveries": int(row.get("deliveries") or 0), "last_delivery": row.get("last_delivery"),
            "last_event": row.get("last_event")}


def sign(secret: bytes, body: bytes) -> str:
    return "sha256=" + hmac.new(secret, body, hashlib.sha256).hexdigest()


def verify(secret: bytes, body: bytes, header: Optional[str]) -> bool:
    if not secret or not header or not header.startswith("sha256="):
        return False
    return hmac.compare_digest(sign(secret, body).encode(), header.strip().encode())


def _rate_ok(hook_id: str) -> bool:
    now = time.time()
    q = _RATE.setdefault(hook_id, deque())
    while q and q[0] < now - 60:
        q.popleft()
    if len(q) >= RATE_PER_MIN:
        return False
    q.append(now)
    return True


def reset() -> None:
    _RATE.clear()
    _APP_SEEN.clear()


# ── the public door ──────────────────────────────────────────────────────────

def _none(status: int) -> Response:
    return Response(status_code=status)


_APP_SEEN: Deque[str] = deque(maxlen=2000)


def app_enabled() -> bool:
    """The GitHub App's own webhook (SPEC §89): a public base URL and an App
    with a webhook secret. Independent of the tracker sync."""
    if not base_url():
        return False
    from ...code import github_app as ga
    row = ga.app_row() if ga.enabled() else None
    return bool(row and ga.secret(row, "webhook_secret"))


async def _body(request: Request) -> Optional[bytes]:
    try:
        if int(request.headers.get("content-length") or 0) > MAX_BODY:
            return None
    except ValueError:
        return None
    body = b""
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_BODY:
            return None
    return body


@router.post("/hooks/github/app")
async def github_app_hook(request: Request):
    """The App's single webhook (SPEC §89): installations added/removed,
    authorizations revoked, and issue events for the trackers syncing through
    an installation. Same door rules as a tracker's hook: signature, size,
    rate, dedupe, and the payload is only a trigger."""
    import json as _json
    from ...code import github_app as ga
    from ...code import github_users
    if not app_enabled():
        return _none(404)
    if not _rate_ok("app"):
        return _none(429)
    body = await _body(request)
    if body is None:
        return _none(413)
    secret = ga.secret(ga.app_row() or {}, "webhook_secret").encode()
    if not verify(secret, body, request.headers.get("x-hub-signature-256")):
        return _none(401)
    event = (request.headers.get("x-github-event") or "").strip().lower()
    delivery = (request.headers.get("x-github-delivery") or "").strip()[:100]
    if event == "ping" or not delivery:
        return _none(204)
    if delivery in _APP_SEEN:
        return _none(204)                                  # a replayed delivery
    _APP_SEEN.append(delivery)
    try:
        payload = _json.loads(body or b"{}")
    except ValueError:
        return _none(400)
    if not isinstance(payload, dict):
        return _none(400)
    try:
        await github_users.on_event(event, payload)
    except Exception:  # noqa: BLE001 — logged without the payload; GitHub does not retry a 500 usefully
        log.exception("github app webhook: %s not handled", event)
    return _none(204)


@router.post("/hooks/github/{hook_id}")
async def github_hook(hook_id: str, request: Request):
    import re
    from . import engine, worker
    if not enabled() or not re.fullmatch(HOOK_RE_PATTERN, hook_id or ""):
        return _none(404)
    row = get(hook_id)
    if row is None:
        return _none(404)
    if not _rate_ok(hook_id):
        return _none(429)
    try:
        if int(request.headers.get("content-length") or 0) > MAX_BODY:
            return _none(413)
    except ValueError:
        return _none(400)
    body = b""
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_BODY:
            return _none(413)
    if not verify(secret_of(row), body, request.headers.get("x-hub-signature-256")):
        return _none(401)
    event = (request.headers.get("x-github-event") or "").strip().lower()
    delivery = (request.headers.get("x-github-delivery") or "").strip()[:100]
    if event == "ping":
        touch(hook_id, "ping")
        return _none(204)
    if event not in EVENTS or not delivery:
        return _none(204)
    try:
        d = await engine.mem0("POST", engine.SYNC + "/deliveries",
                              json={"provider": "github", "delivery_id": delivery})
    except Exception:  # noqa: BLE001 — eri-brain-api down: GitHub retries, polling catches up
        return _none(503)
    if not d.get("new"):
        return _none(204)                                  # a replayed delivery
    try:
        import json as _json
        payload = _json.loads(body or b"{}")
    except ValueError:
        return _none(400)
    full = str(((payload or {}).get("repository") or {}).get("full_name") or "").lower()
    from ..providers import get as provider
    prov = provider("github")
    try:
        repo = prov.parse_ref(row["ref"]) if prov else None
    except Exception:  # noqa: BLE001
        repo = None
    if repo is None or full != f"{repo.owner}/{repo.name}".lower():
        return _none(204)                                  # not this tracker's repository
    touch(hook_id, event)
    engine.hint(f"{row['project_id']}|{row['ref']}")      # the payload is a trigger only
    worker.kick()
    return _none(204)


# ── the webhook-only listener ────────────────────────────────────────────────

#: The whole app of the public port: this one route, nothing else.
hooks_app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
hooks_app.include_router(router)

_SERVER: Any = None
_TASK: Optional[asyncio.Task] = None
log = logging.getLogger("brain-assist.tickets.hooks")


def port() -> int:
    try:
        return int(os.getenv("TICKETS_WEBHOOK_PORT", "8001"))
    except ValueError:
        return 8001


async def start_listener() -> None:
    """Serve :data:`hooks_app` on its own port, in this process (it shares the
    sync worker), only while webhooks are on."""
    global _SERVER, _TASK
    if not (enabled() or app_enabled()) or _TASK is not None:
        return
    import uvicorn

    class _Server(uvicorn.Server):
        @contextlib.contextmanager
        def capture_signals(self):            # the main server owns the signals
            yield

    cfg = uvicorn.Config(hooks_app, host="0.0.0.0", port=port(), lifespan="off", access_log=False,
                         server_header=False, date_header=False, limit_concurrency=32,
                         timeout_keep_alive=5, log_level="warning")
    _SERVER = _Server(cfg)
    _TASK = asyncio.create_task(_SERVER.serve())
    log.warning("webhook listener on port %d", port())


async def stop_listener() -> None:
    global _SERVER, _TASK
    if _SERVER is not None:
        _SERVER.should_exit = True
    if _TASK is not None:
        try:
            await asyncio.wait_for(_TASK, timeout=5)
        except (asyncio.TimeoutError, asyncio.CancelledError, Exception):  # noqa: BLE001
            _TASK.cancel()
    _SERVER, _TASK = None, None
