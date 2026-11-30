"""Mounting of the routers that live in their own top-level modules (memory access, app pairing and login, updates, instance settings, welcome, spaces, projects, tickets, docs, sync, move) and their schema setup."""

from brain_core.auth.deps import require_actor as any_actor, require_admin as admin_only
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
    require_service=require_service, get_registry=lambda: registry(), audit=_audit)
router.include_router(_instance_router)
_instance_router.startup_seed("mem0-api")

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

def _list_space_memories(scope: str, limit: int) -> List[Dict[str, Any]]:
    res = memory.get_all(filters={"user_id": scope}, top_k=limit)
    rows = res.get("results", res) if isinstance(res, dict) else res
    rows = _agent_notes.exclude(list(rows or []))      # SPEC §422: a space agent's scratchpad is not a space memory
    return [{"id": m.get("id"), "memory": m.get("memory"), "created_at": m.get("created_at"),
             "metadata": {k: v for k, v in (m.get("metadata") or {}).items()
                          if k in ("project", "type", "source_ui")}}
            for m in (rows or [])[:limit]]

_spaces_router = _spaces_api.make_router(
    get_store=lambda: _space_store, any_actor=any_actor, admin_only=admin_only,
    get_registry=lambda: registry(), refresh=lambda: _refresh_registry(),
    list_memories=_list_space_memories, require_service=require_service)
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

router.include_router(_projects_api.make_router(
    get_store=lambda: _space_store, any_actor=any_actor, get_registry=lambda: registry(),
    spaces_router=_spaces_router, refresh=lambda: _refresh_registry(),
    require_service=require_service, ticket_count=lambda pid: _ticket_store.ticket_count(pid),
    doc_count=lambda pid: _doc_store.doc_count(pid)))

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
    # SPEC §74: the 0011 columns exist → deletes of tickets and comments go to the trash
    _tickets_api.TRASH["on"] = _tickets_api.ensure_trash_columns(get_pg_conn) in ("present", "applied")
except Exception as _e:
    print(f"trash schema init failed (will be retried at next start): {type(_e).__name__}")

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
