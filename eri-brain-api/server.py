# SPDX-License-Identifier: MPL-2.0
"""eri-brain-api: the FastAPI app, its middleware and its routers.

The code lives in the `brain_api` package, one module per area (memories,
journal, sessions, ask, graph, users, tokens, CRM, calendar…). This file only
builds the app: middleware first, then the routers in the order the routes
were registered when everything was in this one file — order decides which
route answers when two paths overlap, so more specific paths stay first.

`uvicorn server:app` is still the entry point, and the names other code and
the tests read from `server` are re-exported at the bottom.
"""
import logging
import os

import brain_api  # noqa: F401  (first: puts /app/packages on sys.path)
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

import rest_auth
from brain_core.auth import deps as auth_deps
from brain_api.config import BRAIN_DISPLAY_NAME

# uvicorn configures only its own loggers: the root logger stays at WARNING with no handler, so the per-extraction INFO line of
# `brain_api.extract` (counts only, never text) and the queue's never reached `docker logs`. Give these two a level and a handler.
_LOG_HANDLER = logging.StreamHandler()
_LOG_HANDLER.setFormatter(logging.Formatter("%(levelname)s:     %(name)s: %(message)s"))
for _name in ("brain_api.extract", "brain_api.memqueue"):
    _lg = logging.getLogger(_name)
    _lg.setLevel(logging.INFO)
    if not _lg.handlers:
        _lg.addHandler(_LOG_HANDLER)
    _lg.propagate = False

# Name the installation presents itself with (OpenAPI title, /v1/about, eri-brain-mcp's
# OAuth resource). It was hard-wired to the author's server name.
app = FastAPI(title=f"mem0 API — {BRAIN_DISPLAY_NAME}", **rest_auth.docs_kwargs())
app.add_middleware(CORSMiddleware, allow_origins=os.getenv("CORS_ORIGINS", "http://localhost:8769").split(","), allow_methods=["*"], allow_headers=["*"])

# Import-time setup runs here, in the same order as before the split: the mem0
# client and the embedder warm-up (store), the user registry tables and
# brain_core.auth (identity).
from brain_api import store, identity  # noqa: E402,F401

# current_actor(): the request's actor, resolved once, read by
# norm_user() and by the gates below even in routes that do not declare
# a dependency (see brain_core/auth/deps.py).
auth_deps.install_actor_context(app)

from brain_api import (  # noqa: E402
    transformations, status, memories, journal, sessions, facts, ask, graph,
    overview, insights, siyuan, users, services, grants, shared_services,
    internal, tokens, mounts, project_registry, knowledge, tasks, crm,
    calendar, today, feeds, memory_review, history, factkey_restore, factkey_policies, google_connect, google_mail, google_mail_imap, google_drive, google_calendar_token, caldav_sync_credentials, microsoft_connect, microsoft_mail,
    impersonation, phone_sms, agent_notes, proposals, lifecycle, capture, agent_ledger, beliefs, retention, secret_connect, ops, erase, export,
    capabilities, memory_queue, people_signals, people_ingest, people_summary, people_card, pim_routes, pim_sync_calendars, people_photos, second_factor, person_forget,
)

# Registration order = the order of the routes in the single-file server.
# memory_review before memories: /v1/memories/review is not a memory id (SPEC §166)
ROUTERS = (
    transformations, status, memory_review, proposals, lifecycle, history, factkey_restore, factkey_policies, memories, journal, sessions, facts, ask, graph,
    overview, insights, siyuan, users, services, grants, shared_services,
    internal, tokens, mounts, project_registry, knowledge, tasks, crm,
    calendar, today, feeds, google_connect, google_mail, google_mail_imap, google_drive, google_calendar_token, caldav_sync_credentials, microsoft_connect, microsoft_mail, impersonation, phone_sms, agent_notes, capture, agent_ledger, beliefs, retention,
    secret_connect, ops, erase, export, capabilities, memory_queue, people_signals, people_ingest, people_summary, people_card, pim_routes, pim_sync_calendars, people_photos, second_factor, person_forget,
)
for _module in ROUTERS:
    app.include_router(_module.router)
app.middleware("http")(ops.count_requests)
app.add_middleware(capture.BodyLimit)      # SPEC §810: a capture body is size-checked before it is read

# Warm the home page's slow aggregates (stats, CRM birthday index) after a
# restart and keep them warm: no request should pay for a cold cache.
@app.on_event("startup")
async def _warm_home_caches():
    if os.getenv("BRAIN_WARMUP", "1") != "0":
        from brain_api import warm
        warm.start()

@app.on_event("startup")
async def _check_migrations():
    # reliability audit R10: a database behind the code is logged loudly and shown by /health/deep; never fatal
    import asyncio
    await asyncio.to_thread(ops.check_migrations_at_startup)

@app.on_event("startup")
async def _register_service_token():
    # SPEC §788: enforce is the default, so the stack's own bearer must be a registered token.
    import asyncio
    await asyncio.to_thread(tokens.register_service_token)
    await asyncio.to_thread(tokens.register_readonly_service_token)      # optional BRAIN_REST_TOKEN_RO
    await asyncio.to_thread(tokens.register_assist_token)                # optional BRAIN_REST_TOKEN_ASSIST

@app.on_event("startup")
async def _google_mirror_worker():
    # Opt-in: only when Google is configured (GOOGLE_OAUTH_*, WEB_PUBLIC_URL) and a connector key exists.
    try:
        from brain_api import google_worker
        google_worker.quiet_http_logs()
        google_worker.start()
    except Exception as e:      # an optional feature never stops the API from starting
        print(f"google mirror worker not started: {type(e).__name__}")

# REST bearer auth (same sbmcp_* tokens as the MCP layer). Mode via
# REST_AUTH_MODE: off | log | enforce. /v1/mcp-tokens/verify stays public —
# the MCP verifiers call it with only a hash, before any auth exists.
rest_auth.install(app, store.get_pg_conn,
                  public_paths=("/v1/about", "/v1/mcp-tokens/verify", "/health/deep", "/metrics"))

# ── Re-exports: what other code and the tests read as `server.<name>` ─────────
import httpx  # noqa: E402,F401
import instance_settings  # noqa: E402,F401
from brain_api.config import (  # noqa: E402,F401
    CALDAV_FAMILY_CALENDARS, CALDAV_OWNER, NC_PASS, NC_URL, NC_USER,
    WEALTHFOLIO_OWNER, WEALTHFOLIO_URL, conn_catalog,
)
from brain_api.store import get_pg_conn, memory  # noqa: E402,F401
from brain_api.identity import (  # noqa: E402,F401
    _REG_CACHE, _SERVICE_TOKEN_NAMES, _clamp_users, _refresh_registry,
    _scope_resolver, _space_store, _verify_mcp_local, known_users,
    merge_scopes, norm_user, registry, service_config,
)
from brain_api.audit import _audit_views, _ensure_audit_table  # noqa: E402,F401
from brain_api.models import CalendarEventCreate  # noqa: E402,F401
from brain_api.calendar import (  # noqa: E402,F401
    _cal_add_alarm, _cal_only, _caldav_creds_for, _caldav_sources,
)
from brain_api.tasks import _assist_internal_token, _assist_tasks, _task_overdue  # noqa: E402,F401
from brain_api.feeds import _wealthfolio_cookie, _wealthfolio_target, _wf_auth  # noqa: E402,F401
from brain_api.graph import SNAP_DIR, _kuzu, _siyuan_notebook_owner_map  # noqa: E402,F401
from brain_api.overview import _SUPPORT_CACHE  # noqa: E402,F401
from brain_api.insights import INSIGHTS_ENABLED  # noqa: E402,F401
from brain_api.tokens import TokenVerifyRequest, verify_mcp_token  # noqa: E402,F401
from brain_api.mounts import _instance_router  # noqa: E402,F401

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("server:app", host="0.0.0.0", port=8050, reload=False)
