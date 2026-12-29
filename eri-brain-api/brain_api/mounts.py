# SPDX-License-Identifier: MPL-2.0
"""Mounting of the routers that live in their own top-level modules (memory access, app pairing and login, updates, instance settings, welcome, spaces, projects, tickets, docs, sync, move) and their schema setup."""

from brain_core.auth.deps import require_actor as any_actor, require_admin as admin_only
import os
from typing import Any, Dict, List
from fastapi import APIRouter
from .store import get_pg_conn, memory
from . import agent_notes as _agent_notes
from .identity import _refresh_registry, _space_store, registry, require_service
from .audit import _audit
from .tokens import TokenCreateRequest, _ensure_mcp_tokens_table, create_mcp_token

router = APIRouter()

# ── Memory access: agent scope with owner, grants, gateway ───────────────────
# Modules separate from server.py (see memory_access.py): here only the mounting.
import memory_access  # noqa: E402
router.include_router(memory_access.make_router(
    get_pg_conn=get_pg_conn, any_actor=any_actor, admin_only=admin_only,
    get_registry=lambda: registry(), refresh=lambda: _refresh_registry()))

# ── One-time pairing codes for «Collega l'app» (audit 2026-10-11, finding 21) ─
# The QR carries a 5-minute single-use code, never the token: see app_pairing.py.
import app_pairing  # noqa: E402
router.include_router(app_pairing.make_router(
    get_pg_conn=get_pg_conn, any_actor=any_actor, create_token=create_mcp_token,
    token_request=TokenCreateRequest, ensure_tokens_table=_ensure_mcp_tokens_table,
    require_service=require_service))

# ── «Accedi con Pocket ID» (SPEC §94): brain-assist verifies the provider's
# id_token and maps it to one user; here only the device token is minted
# (same rules as «Collega l'app») or revoked. See app_login.py.
import app_login  # noqa: E402
from brain_core.auth.actor import Actor as _LoginActor  # noqa: E402
router.include_router(app_login.make_router(
    get_pg_conn=get_pg_conn, require_service=require_service, create_token=create_mcp_token,
    token_request=TokenCreateRequest, ensure_tokens_table=_ensure_mcp_tokens_table,
    get_registry=lambda: registry(),
    make_actor=lambda uid: _LoginActor(user_id=uid, is_admin=False, via="app-login", scopes=[uid]),
    audit=lambda act, target, action, **kw: _audit(act, target, action, **kw)))

# ── Sistema → Aggiornamenti (admins only) ──────────────────────────────────────
# Reads the snapshot that scripts/container_updates.py writes on the host: here
# no Docker access. See system_updates.py.
import system_updates  # noqa: E402
router.include_router(system_updates.make_router(admin_only=admin_only))

# ── Sistema → Istanza: installation settings ─────────────────────────────────
# Assistant name, voice, models, timezone, STT vocabulary: environment >
# value saved by the dashboard > neutral default. See instance_settings.py and
# packages/brain_core/instance.py. The seed copies once into the DB the
# values that this service's environment sets, without changing anything.
import instance_settings  # noqa: E402
_instance_router = instance_settings.make_router(
    get_pg_conn=get_pg_conn, any_actor=any_actor, admin_only=admin_only,
    require_service=require_service, get_registry=lambda: registry(), audit=_audit,
    # a saved module toggle must show in /v1/capabilities at once, not after its 20 s cache
    on_change=lambda: __import__("brain_api.capabilities", fromlist=["x"])._CACHE.update(exp=0.0))
router.include_router(_instance_router)
_instance_router.startup_seed("eri-brain-api")

# ── First start: the dashboard welcome (#381) ─────────────────────────────────
# Per person, in brain_settings (`welcome:<user_id>`). See welcome.py.
import welcome as _welcome  # noqa: E402
router.include_router(_welcome.make_router(get_pg_conn=get_pg_conn, any_actor=any_actor))

# ── Person's cold start: onboarding state (SPEC §220) ─────────────────────────
# `onboarding:<user_id>` in brain_settings, same scheme as the welcome.
import onboarding as _onboarding  # noqa: E402
router.include_router(_onboarding.make_router(get_pg_conn=get_pg_conn, any_actor=any_actor,
                                              require_service=require_service, admin_only=admin_only))

# ── Spaces: workspaces, members, project members (SPEC §49) ──────────────────
# Pure rules in brain_core.scopes.spaces; here only the mounting. The schema is
# migration 0006 executed as is (spaces.ensure_spaces_tables), only
# if the database does not already have it.
import spaces as _spaces_api  # noqa: E402
import project_storage_sync as _pss  # noqa: E402

def _list_space_memories(scope: str, limit: int) -> List[Dict[str, Any]]:
    res = memory.get_all(filters={"user_id": scope}, top_k=limit)
    rows = res.get("results", res) if isinstance(res, dict) else res
    rows = _agent_notes.exclude(list(rows or []))      # SPEC §422: a space agent's scratchpad is not a space memory
    return [{"id": m.get("id"), "memory": m.get("memory"), "created_at": m.get("created_at"),
             "metadata": {k: v for k, v in (m.get("metadata") or {}).items()
                          if k in ("project", "type", "source_ui")}}
            for m in (rows or [])[:limit]]

_storage_hook = _pss.make_hook(lambda: _space_store)
_spaces_router = _spaces_api.make_router(
    get_store=lambda: _space_store, any_actor=any_actor, admin_only=admin_only,
    get_registry=lambda: registry(), refresh=lambda: _refresh_registry(),
    list_memories=_list_space_memories, require_service=require_service,
    # SPEC 1001 P2: a member change re-derives the Files grants of the project's linked folders (flag PROJECT_STORAGE_REFS, off)
    members_changed=_storage_hook)
router.include_router(_spaces_router)

# First-class projects (SPEC §51): a container in a space, optional
# attachments; double write with the historical `projects` registry.
import projects as _projects_api  # noqa: E402
# Native tickets of work projects (SPEC §58): Postgres, next to the
# projects; a ticket's space is that of its project.
import tickets as _tickets_api  # noqa: E402
_ticket_store = _tickets_api.PgTicketStore(get_pg_conn)
# Decisioni e documenti dei progetti (SPEC §61)
import project_docs as _docs_api  # noqa: E402
_doc_store = _docs_api.PgDocStore(get_pg_conn)

# Project faces and templates (design 2026-12-05-business-projects, migration 0029)
import project_faces as _faces_api  # noqa: E402
from brain_core.scopes import spaces as _sp_core  # noqa: E402
from brain_core.scopes import tickets as _tk_core  # noqa: E402
from ticketing.common import GOALS as _GOALS  # noqa: E402
_face_store = _faces_api.PgFaceStore(get_pg_conn)


def _new_doc_id() -> str:
    return _docs_api.DOC_PREFIX + _sp_core.new_ulid()


def _new_goal_id() -> str:
    return _tk_core.new_ticket_id().replace("tk_", "tg_")


router.include_router(_projects_api.make_router(
    get_store=lambda: _space_store, any_actor=any_actor, get_registry=lambda: registry(),
    spaces_router=_spaces_router, refresh=lambda: _refresh_registry(),
    require_service=require_service, ticket_count=lambda pid: _ticket_store.ticket_count(pid),
    doc_count=lambda pid: _doc_store.doc_count(pid),
    get_faces=lambda: _face_store, new_doc_id=_new_doc_id, new_goal_id=_new_goal_id,
    goals_on=lambda: _GOALS["on"],
    storage_changed=_storage_hook,
    storage_sync=lambda sid, pid, who, dry: _pss.sync_counts(_space_store, sid, pid, who, dry_run=dry)))

router.include_router(_tickets_api.make_router(
    get_store=lambda: _ticket_store, get_space_store=lambda: _space_store,
    any_actor=any_actor, spaces_router=_spaces_router))
# SPEC §59: brain-assist acts AS the person (ERI's ticket tools), and reads
# every work space's events for the notifications — service credential only.
router.include_router(_tickets_api.make_router(
    get_store=lambda: _ticket_store, get_space_store=lambda: _space_store,
    any_actor=_tickets_api.internal_actor(require_service, lambda: registry()),
    spaces_router=_spaces_router, internal=True))
router.include_router(_tickets_api.make_events_router(
    get_store=lambda: _ticket_store, require_service=require_service))
# SPEC §61: decisions/documents and a project's memories — for people, and for
# brain-assist's project hub as the person (internal).
for _internal in (False, True):
    router.include_router(_docs_api.make_router(
        get_store=lambda: _doc_store, get_space_store=lambda: _space_store,
        any_actor=(_tickets_api.internal_actor(require_service, lambda: registry())
                   if _internal else any_actor),
        spaces_router=_spaces_router, list_memories=_list_space_memories, internal=_internal))

# Faces routes: for people, and for brain-assist as the person (internal)
for _internal in (False, True):
    router.include_router(_faces_api.make_router(
        get_store=lambda: _face_store, get_space_store=lambda: _space_store,
        any_actor=(_tickets_api.internal_actor(require_service, lambda: registry())
                   if _internal else any_actor),
        spaces_router=_spaces_router, internal=_internal, new_doc_id=_new_doc_id,
        new_goal_id=_new_goal_id, goals_on=lambda: _GOALS["on"]))

# Tracker sync (SPEC §68): brain-assist polls the forge with the space's
# credential and writes each remote issue here in one transaction.
import ticket_sync as _sync_api  # noqa: E402
_sync_store = _sync_api.PgSyncStore(get_pg_conn)
router.include_router(_sync_api.make_router(
    get_store=lambda: _sync_store, get_space_store=lambda: _space_store,
    get_ticket_store=lambda: _ticket_store, spaces_router=_spaces_router,
    any_actor=any_actor, require_service=require_service))

# Moving a project to another space (SPEC §57): the Postgres half
# (project, memories with its slug, move log, audit in both
# spaces). brain-assist drives the phases and moves its own archives.
import project_move as _move_api  # noqa: E402
_move_store = _move_api.PgMoveStore(get_pg_conn)
router.include_router(_move_api.make_router(
    get_store=lambda: _space_store, get_move_store=lambda: _move_store,
    get_registry=lambda: registry(), spaces_router=_spaces_router,
    require_service=require_service, refresh=lambda: _refresh_registry(),
    ticket_count=lambda pid: _ticket_store.ticket_count(pid)))

# ERI Note's own store (SPEC §243): notes for a person without Nextcloud, reached
# by brain-assist on /v1/internal/notes (service credential only).
import notes_store as _notes_api  # noqa: E402
_note_service = _notes_api.NoteService(_notes_api.PgNoteStore(get_pg_conn))


def _is_personal(user_id: str) -> bool:
    """Notes are personal: a registry human, never a shared group or an agent."""
    u = (registry().get("users") or {}).get(user_id) or {}
    return bool(u) and u.get("kind") == "human" and bool(u.get("active", True))


router.include_router(_notes_api.make_router(
    get_service=lambda: _note_service, require_service=require_service, is_personal=_is_personal))

# The native wiki (SPEC §806): a vault of Markdown files under WIKI_ROOT plus a rebuildable index.
# Off unless WIKI_ENABLED=1 (routes answer 404 `wiki.disabled`). Built lazily: a server that never
# turns it on never touches the vault folder. Rules and routes live in wikilib/.
import wikilib as _wiki_pkg  # noqa: E402
from wikilib import routes as _wiki_routes  # noqa: E402
_WIKI = {}


def _wiki_service():
    if "svc" not in _WIKI:
        from wikilib.access import WikiAccess
        from wikilib.index import PgWikiIndex
        from wikilib.service import WikiService
        from wikilib.vault import FsVault
        from .identity import _scope_resolver
        from brain_core.scopes import spaces as _sp

        def member_of(space_id, act):
            try:
                _s, ms = _spaces_router.load_space(space_id, act)
                return ms
            except Exception:                                   # noqa: BLE001 — a refusal is «no»
                return None

        def project_exists(space_id, project_id):
            try:
                return _space_store.get_project(space_id, project_id) is not None
            except Exception:                                   # noqa: BLE001
                return False

        access = WikiAccess(
            memberships=lambda uid: _space_store.memberships_of(uid),
            member_of=member_of,
            shared_scopes=lambda act: [s for s in _scope_resolver.memberships(getattr(act, "user_id", ""))
                                       if (registry().get("users", {}).get(s) or {}).get("kind") == "shared"],
            project_exists=project_exists,
            project_ids=lambda sid: _space_store.project_ids(sid),
            enabled=lambda: _sp.spaces_enabled())
        from wikilib.transfer import http_ocr
        from .config import SIYUAN_URL, _siyuan_headers
        ocr_url = os.getenv("OCR_PROXY_URL", "").strip()

        def siyuan_fetch(box):
            # read-only: SQL lists the notebook's documents, exportMdContent gives each one's Markdown
            import httpx
            h, base = _siyuan_headers(), SIYUAN_URL
            rows = httpx.post(f"{base}/api/query/sql", headers=h, timeout=30,
                              json={"stmt": f"SELECT id, hpath FROM blocks WHERE type='d' AND box='{box}' LIMIT 2000"}
                              ).json().get("data") or []
            out = []
            for r in rows:
                d = httpx.post(f"{base}/api/export/exportMdContent", headers=h, json={"id": r["id"]}, timeout=30).json()
                out.append((r.get("hpath") or "/untitled", ((d.get("data") or {}).get("content")) or ""))
            return out

        def siyuan_allowed(act):                       # the SiYuan tab is owner-only (SPEC §237)
            return bool(getattr(act, "is_admin", False)) or getattr(act, "user_id", "") == registry().get("primary")

        from wikilib.rag import RagSync
        from .config import RAG_API, _REST_H

        def rag_request(method, path, json=None, params=None):
            import httpx
            r = httpx.request(method, f"{RAG_API}{path}", json=json, params=params, headers=_REST_H, timeout=60)
            if r.status_code >= 400:
                raise RuntimeError(f"rag {r.status_code}")
            return r.json() if r.content else None

        def daily_blocks(act, date):
            """Read-only blocks of the person's own day: diary, open tasks due that day, calendar events."""
            import asyncio
            from datetime import date as _d, timedelta
            from . import calendar as _cal, journal as _jr, tasks as _tk
            uid, blocks = act.user_id, []
            try:
                j = _jr.list_journal(user_id=uid, date_from=date, date_to=date, limit=20).get("results") or []
                blocks.append({"kind": "journal", "lines": [(m.get("memory") or "")[:300] for m in j]})
            except Exception:                                   # noqa: BLE001 — a source that fails is just absent
                pass
            try:
                t = asyncio.run(_tk.tasks_list(user_id=uid, done="false")).get("tasks") or []
                blocks.append({"kind": "tasks", "lines": [str(x.get("title") or x.get("summary") or "")[:200] for x in t
                                                          if str(x.get("due") or "")[:10] == date]})
            except Exception:                                   # noqa: BLE001
                pass
            try:
                end = (_d.fromisoformat(date) + timedelta(days=1)).isoformat()
                ev = _cal.calendar_list_events(start=date, end=end, user_id=uid)
                ev = ev.get("events", ev) if isinstance(ev, dict) else ev
                blocks.append({"kind": "calendar", "lines": [f"{str(e.get('start') or '')[11:16]} {e.get('summary') or ''}".strip()
                                                             for e in (ev or [])][:30]})
            except Exception:                                   # noqa: BLE001
                pass
            return [b for b in blocks if b["lines"]]

        _WIKI["svc"] = WikiService(FsVault(os.getenv("WIKI_ROOT", "/data/wiki")), PgWikiIndex(get_pg_conn), access,
                                   rag=RagSync(rag_request) if os.getenv("WIKI_RAG", "1") != "0" else None,
                                   daily_blocks=daily_blocks,
                                   ocr=http_ocr(ocr_url) if ocr_url else None,
                                   siyuan=siyuan_fetch if SIYUAN_URL else None, siyuan_allowed=siyuan_allowed)
    return _WIKI["svc"]


router.include_router(_wiki_routes.make_router(get_service=_wiki_service, any_actor=any_actor))
router.include_router(_wiki_routes.make_router(
    get_service=_wiki_service, internal=True,
    any_actor=_tickets_api.internal_actor(require_service, lambda: registry())))

def _wiki_scan_loop():
    """Every WIKI_SCAN_S seconds (default 300): pick up files edited outside ERI (an Obsidian user, a git pull)."""
    import threading
    import time as _t

    def run():
        every = max(60, int(os.getenv("WIKI_SCAN_S", "300") or 300))
        while True:
            _t.sleep(every)
            try:
                svc = _wiki_service()
                nightly = _t.strftime("%H") == os.getenv("WIKI_NIGHT_HOUR", "03") and _t.strftime("%j") != _WIKI.get("night")
                svc.scan_all(resync=nightly)
                if nightly:
                    _WIKI["night"] = _t.strftime("%j")
                    mdir = os.getenv("WIKI_MIRROR_DIR", "")
                    if mdir and os.getenv("WIKI_MIRROR_APPLY", "0") == "1":      # opt-in; otherwise the dry run is on demand
                        from wikilib import mirror as _mir
                        for w in svc.index.list_wikis():
                            try:
                                _mir.mirror(svc.vault, w["space"], w["slug"], mdir, dry_run=False)
                            except Exception as e:                          # noqa: BLE001
                                print(f"wiki mirror {w['slug']}: {type(e).__name__}")
            except Exception as e:                                  # noqa: BLE001
                print(f"wiki scan failed: {type(e).__name__}")
    threading.Thread(target=run, name="wiki-scan", daemon=True).start()


try:
    if _wiki_routes.wiki_enabled():
        _wiki_pkg.ensure_wiki_tables(get_pg_conn)
        if os.getenv("PYTEST_CURRENT_TEST") is None:
            _wiki_scan_loop()
except Exception as _e:
    print(f"wiki schema init failed (will be retried at next start): {type(_e).__name__}")

try:
    _notes_api.ensure_notes_tables(get_pg_conn)
except Exception as _e:
    print(f"notes schema init failed (will be retried at next start): {type(_e).__name__}")

try:
    _spaces_api.ensure_spaces_tables(get_pg_conn)
except Exception as _e:
    print(f"spaces schema init failed (will be retried at next start): {type(_e).__name__}")

try:
    _spaces_api.ensure_token_binding(get_pg_conn)
except Exception as _e:
    print(f"token binding schema init failed (will be retried at next start): {type(_e).__name__}")

try:
    _spaces_api.PROJECT_COLOR["on"] = _spaces_api.ensure_project_color(get_pg_conn) in ("present", "applied")
except Exception as _e:
    print(f"project color schema init failed (will be retried at next start): {type(_e).__name__}")

try:
    _tickets_api.ensure_tickets_tables(get_pg_conn)
except Exception as _e:
    print(f"tickets schema init failed (will be retried at next start): {type(_e).__name__}")

try:
    _docs_api.ensure_docs_tables(get_pg_conn)
except Exception as _e:
    print(f"project docs schema init failed (will be retried at next start): {type(_e).__name__}")

try:
    _faces_api.FACES["on"] = _faces_api.ensure_project_faces(get_pg_conn) in ("present", "applied")
except Exception as _e:
    print(f"project faces schema init failed (will be retried at next start): {type(_e).__name__}")

try:
    # SPEC §74: the 0011 columns exist → deletes of tickets and comments go to the trash
    _tickets_api.TRASH["on"] = _tickets_api.ensure_trash_columns(get_pg_conn) in ("present", "applied")
except Exception as _e:
    print(f"trash schema init failed (will be retried at next start): {type(_e).__name__}")

try:
    # 0043: the quarantine column exists → external tracker text can be held for review
    _tickets_api.QUARANTINE["on"] = _tickets_api.ensure_quarantine_columns(get_pg_conn) in ("present", "applied")
except Exception as _e:
    print(f"quarantine schema init failed (will be retried at next start): {type(_e).__name__}")

try:
    # SPEC §106.1: the 0013 table exists → project goals are available
    _tickets_api.GOALS["on"] = _tickets_api.ensure_goals_schema(get_pg_conn) in ("present", "applied")
except Exception as _e:
    print(f"goals schema init failed (will be retried at next start): {type(_e).__name__}")

try:
    # SPEC §778: the 0022 columns exist → the project board is available
    _tickets_api.BOARD["on"] = _tickets_api.ensure_board_schema(get_pg_conn) in ("present", "applied")
except Exception as _e:
    print(f"board schema init failed (will be retried at next start): {type(_e).__name__}")

try:
    # SPEC §69: the outbox exists → local changes of synced tickets queue their push
    _tickets_api.OUTBOX["on"] = _sync_api.ensure_sync_tables(get_pg_conn) in ("present", "applied")
except Exception as _e:
    print(f"ticket sync schema init failed (will be retried at next start): {type(_e).__name__}")
