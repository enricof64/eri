# SPDX-License-Identifier: MPL-2.0
"""Orchestrated hard delete of a person, a space or a project (GDPR art. 17; audit 2026-12-04 P-1, P-17).

    POST /v1/admin/erase   {"kind": "user"|"space"|"project", "id": "...", "scope": "<space scope>" (project only),
                            "confirm": "<the exact id>"}                       administrators only

* DRY RUN BY DEFAULT. Without `confirm` nothing is changed: the answer is the same report a live run gives, with
  the number of rows each layer WOULD remove. `confirm` must be the exact id of the target (not `true`): a stale
  request or a pasted command cannot erase someone else.
* A person is erased only after they were DEACTIVATED (`DELETE /v1/users/{id}` stays what it was: it deactivates,
  it never deletes data). The primary user, shared scopes and workspace scopes of a LIVE space are refused.
* One registry of layers drives the dry run, the live run and the audit: a layer is `(name, count, erase)` over the
  SAME selector, so the preview cannot drift from what is deleted. Order: derived copies first (graph cache, Kuzu,
  snapshots, the RAG index, brain-assist's stores, capture, notes, settings, tokens), the raw `mem0_memories` rows
  LAST, the registry tombstone after them. Every layer is idempotent: a half-finished run is finished by running
  it again (`brain_core.retention.purge_layers`, the same helper the retention job uses).
* If a layer in ANOTHER service (RAG, brain-assist) cannot be reached, every layer that CAN run still runs, the
  memories included (a deleted space must not keep its memories because a neighbour was down); only the registry
  tombstone is held back, and the answer says `status: partial` with the failed layers. Repeat the same request: the
  target is found again through its deactivated registry row. Nothing is reported as erased that is not.
* Audit: an intent row before a live run and a result row after it (`brain_admin_audit`), counts and layer
  names only. Never a text, never a title.
* `not_erased` in every answer: what this endpoint cannot reach (backups and how long they live, contributions the
  person made to a SHARED scope, Monica contacts, the Nextcloud mirror of a Google calendar...).

Rule for shared scopes (written down because it is a choice): a fact or document the person put in a shared scope
(`family`, a project) belongs to that scope, not to them. It is NOT deleted; the answer counts what was authored
by them where the store records an author, and the person may ask for those to be edited one by one.
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import httpx
from brain_core import retention as _ret
from brain_core.auth.deps import require_admin as admin_only
from brain_core.scopes import ownership as _own
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from .config import RAG_API, _REST_H
from .identity import _lc, registry, require_service
from .store import get_pg_conn

router = APIRouter()
log = logging.getLogger("brain.erase")

ID_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,63}$")
SPACE_ID_RE = re.compile(r"^ws_[0-9A-Za-z]{26}$")
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,95}$")
ERASED_KEY = "erased:"            # brain_settings row left behind: the id cannot be re-registered on leftovers

#: Backups are outside the repo and outside this process. Said in every answer.
BACKUP_NOTE = ("Database dumps (14 days) and the offsite restic snapshots still hold this data until they age out; "
               "see docs/privacy/retention-and-erasure.md")


@dataclass
class Target:
    kind: str                       # user | space | project
    id: str
    scopes: List[str]               # the mem0 scopes (user_id values) the data lives under
    slug: str = ""                  # project only
    person: str = ""                # user only
    space_ids: List[str] = field(default_factory=list)   # brain_spaces ids whose CONTENT goes: `personal:<id>` / `ws_<ulid>`

    @property
    def is_project(self) -> bool:
        return self.kind == "project"


class Unreachable(RuntimeError):
    """A layer in another service could not be reached or refused."""


class Skipped(Exception):
    """A layer that cannot be done in this deployment (not a failure to repeat): said in `not_erased`, never as erased."""


@dataclass
class Layer:
    name: str
    kinds: Tuple[str, ...]
    count: Callable[[Target], int]
    erase: Callable[[Target], int]
    external: bool = False
    stmts: Tuple[Tuple[str, str], ...] = ()      # (table, where) of a plain SQL layer: read by the static test of the SQL


# ── SQL helpers ──────────────────────────────────────────────────────────────

def _missing_table(e: Exception) -> bool:
    return getattr(e, "pgcode", None) == "42P01"


def _run(sql: str, params: tuple, fetch: bool) -> int:
    conn = get_pg_conn()
    try:
        try:
            with conn, conn.cursor() as cur:
                cur.execute(sql, params)
                if fetch:
                    row = cur.fetchone()
                    return int(row[0]) if row else 0
                return int(cur.rowcount or 0)
        except Exception as e:            # a table of a module that was never migrated holds nothing
            if _missing_table(e):
                return 0
            raise
    finally:
        conn.close()


_TAGGED = "(payload->>'project' = %s OR payload->'metadata'->>'project' = %s)"


def _mem_where(t: Target) -> Tuple[str, tuple]:
    if t.is_project:
        return f"payload->>'user_id' = ANY(%s) AND {_TAGGED}", (t.scopes, t.slug, t.slug)
    return "payload->>'user_id' = ANY(%s)", (t.scopes,)


def _stmt_layer(name: str, specs: Sequence[Tuple[str, str]], kinds=("user", "space"),
                params: Callable[[Target], tuple] = lambda t: (t.scopes,)) -> Layer:
    """`specs` = [(table, where)]: counted and deleted with the SAME where clause, in the order given."""
    def count(t: Target) -> int:
        return sum(_run(f"SELECT count(*) FROM {tb} WHERE {w}", params(t), True) for tb, w in specs)

    def erase(t: Target) -> int:
        return sum(_run(f"DELETE FROM {tb} WHERE {w}", params(t), False) for tb, w in specs)
    return Layer(name, tuple(kinds), count, erase, stmts=tuple(specs))


# ── layers that need more than a statement ───────────────────────────────────

def _graph_cache_layer() -> Layer:
    def where(t: Target) -> Tuple[str, tuple]:
        if t.is_project:
            w, p = _mem_where(t)
            return f"memory_id IN (SELECT id::text FROM mem0_memories WHERE {w})", p
        return "user_id = ANY(%s)", (t.scopes,)
    return Layer("graph_cache",
                 ("user", "space", "project"),
                 lambda t: _run(f"SELECT count(*) FROM mem_graph_cache WHERE {where(t)[0]}", where(t)[1], True),
                 lambda t: _run(f"DELETE FROM mem_graph_cache WHERE {where(t)[0]}", where(t)[1], False))


def _memory_ids(t: Target) -> List[str]:
    w, p = _mem_where(t)
    conn = get_pg_conn()
    try:
        with conn, conn.cursor() as cur:
            cur.execute(f"SELECT id::text FROM mem0_memories WHERE {w}", p)
            return [r[0] for r in cur.fetchall()]
    finally:
        conn.close()


def _history_layer() -> Layer:
    """mem0's own change log keeps the old and new text of every edit, next to the process (audit P-3)."""
    msg = ("mem0's own change log (history.db, the old and new text of each edit) could not be reached from this process: "
           "clear it by hand (docs/privacy/OWNER-ACTIONS.md)")

    def count(t: Target) -> int:
        from .memories import _mem0_history_handle
        if _mem0_history_handle() is None:
            raise Skipped(msg)
        return len(_memory_ids(t))

    def erase(t: Target) -> int:
        from .memories import _purge_mem0_history
        n = _purge_mem0_history(_memory_ids(t))
        if n is None:
            raise Skipped(msg)
        return n                       # the rows really deleted, not the number of ids asked for
    return Layer("memory_history", ("user", "space", "project"), count, erase)


def _memories_layer() -> Layer:
    """The raw rows: text, vector, journal, diary, coding sessions, the supersession trail. LAST."""
    def where(t: Target):
        return _mem_where(t)
    return Layer("memories", ("user", "space", "project"),
                 lambda t: _run(f"SELECT count(*) FROM mem0_memories WHERE {where(t)[0]}", where(t)[1], True),
                 lambda t: _run(f"DELETE FROM mem0_memories WHERE {where(t)[0]}", where(t)[1], False))


def _safe_child(base: str, name: str) -> Optional[str]:
    """`base/name` when it is a DIRECT child of `base` and `name` is a plain id; None otherwise.

    The id comes from a registry, but this is an rmtree: it is checked as if it came from a stranger.
    `""`, `.`, `..`, `a/b`, an absolute path and a symlink that leaves `base` all return None."""
    if not name or not ID_RE.match(name) or name in (".", ".."):
        return None
    real_base = os.path.realpath(base)
    path = os.path.join(base, name)
    real = os.path.realpath(path)
    if os.path.dirname(real) != real_base or real == real_base:
        return None
    return path


def _graph_files(t: Target) -> List[str]:
    from . import graph as g
    out: List[str] = []
    for s in t.scopes:
        p = _safe_child(g.KUZU_BASE, s)
        if p:
            out += [x for x in (p, p + ".wal", p + ".lock") if os.path.lexists(x)]
        snap = _safe_child(g.SNAP_DIR, f"{s}.json") if ID_RE.match(f"{s}.json") else None
        if snap and os.path.lexists(snap):
            out.append(snap)
    return out


def _graph_files_layer() -> Layer:
    def erase(t: Target) -> int:
        from . import graph as g
        for s in t.scopes:                       # close and forget the cached connection before the files go
            c = g._kuzu_conns.pop(s, None)
            for closer in ("close",):
                try:
                    getattr(c, closer)()
                except Exception:               # noqa: BLE001 - a connection object without close()
                    pass
        n = 0
        for p in _graph_files(t):
            if os.path.isdir(p) and not os.path.islink(p):
                shutil.rmtree(p, ignore_errors=True)
            else:
                try:
                    os.remove(p)
                except FileNotFoundError:
                    continue
            n += 1
        return n
    return Layer("graph_files", ("user", "space", "project"), lambda t: len(_graph_files(t)), erase)


def _access_layer() -> Layer:
    def erase(t: Target) -> int:
        n = 0
        from .users import _revoke_access_of
        for s in t.scopes:
            _revoke_access_of(s)
            n += 1
        return n
    return Layer("access", ("user",),
                 lambda t: _run("SELECT count(*) FROM mcp_tokens WHERE split_part(user_scope, '+', 1) = ANY(%s)",
                                (t.scopes,), True), erase)


# ── cross-service layers ─────────────────────────────────────────────────────

def _assist_token() -> str:
    from .tasks import _assist_internal_token
    return _assist_internal_token()


def _call(base: str, path: str, headers: Dict[str, str], body: Dict[str, Any], who: str) -> Dict[str, Any]:
    try:
        r = httpx.post(f"{base}{path}", json=body, headers=headers, timeout=120.0)
    except httpx.HTTPError as e:
        raise Unreachable(f"{who} unreachable ({type(e).__name__})") from e
    if r.status_code >= 400:
        raise Unreachable(f"{who} answered HTTP {r.status_code}")
    try:
        return r.json()
    except ValueError as e:
        raise Unreachable(f"{who} answered a non-JSON body") from e


def _rag_layer() -> Layer:
    def go(t: Target, dry: bool) -> int:
        n = 0
        for s in t.scopes:
            d = _call(RAG_API, "/v1/admin/erase-scope", _REST_H,
                      {"user_id": s, "dry_run": dry, "project": t.slug}, "the document index")
            n += int(d.get("removed", 0) or 0)
        return n
    return Layer("rag_documents", ("user", "space", "project"), lambda t: go(t, True), lambda t: go(t, False),
                 external=True)


def module_enabled(name: str) -> bool:
    """Is an optional module (e.g. `assist`) installed in this deployment? `ERI_MODULES` (comma-separated) lists the
    modules that exist; unset or empty means all of them (the historical behaviour). `assist` is also off when
    `ASSIST_URL` is SET but empty."""
    name = name.strip().lower()
    listed = [m.strip().lower() for m in (os.getenv("ERI_MODULES") or "").split(",") if m.strip()]
    if listed and name not in listed:
        # a configured ASSIST_INTERNAL_TOKEN means an assistant IS reachable (an essential install with ERI_MODULES=finance
        # names no `assist` and still holds chats): its layer must run. Skipped only with no token AND no `assist`.
        if name == "assist" and _assist_token():
            return True
        return False
    if name == "assist" and os.getenv("ASSIST_URL") is not None and not os.getenv("ASSIST_URL", "").strip():
        return False
    return True


ASSIST_ABSENT = "brain-assist is not installed here (ERI_MODULES / empty ASSIST_URL): its layer was skipped"


def assist_base() -> str:
    return (os.getenv("ASSIST_URL") or "http://brain-assist:8000").rstrip("/")


def _assist_layer() -> Layer:
    base = assist_base()

    def go(t: Target, dry: bool) -> int:
        if not module_enabled("assist"):
            raise Skipped(ASSIST_ABSENT)
        tok = _assist_token()
        if not tok:
            raise Unreachable("brain-assist: ASSIST_INTERNAL_TOKEN is not configured on eri-brain-api")
        d = _call(base, "/v1/internal/erase", {"Authorization": f"Bearer {tok}"},
                  {"user_ids": t.scopes, "kind": t.kind, "slug": t.slug, "dry_run": dry}, "brain-assist")
        return int(d.get("removed", 0) or 0)
    return Layer("assist_stores", ("user", "space"), lambda t: go(t, True), lambda t: go(t, False), external=True)


# ── eri-pim: contacts, calendars, the timeline of people ─────────────────────

PIM_ABSENT = "eri-pim is not configured here (no ERI_PIM_ACTOR_SECRET): its layer was skipped"
PIM_OFF = ("eri-pim is switched off (pim.enabled is false), so nothing was removed from it: switch it on to erase, or "
           "erase the pim schema by hand")

#: Every table of schema `pim` and what happens to it when a person is erased. tests/test_erase.py reads the migrations and
#: fails when a table is in neither list: the user_id coverage test cannot see `owner_scope` or `person_id`.
PIM_ERASED = {
    "person": "by owner_scope", "addressbook": "by owner_scope", "calendar": "by owner_scope",
    "card": "cascade of the address book (and one by one when a person is forgotten)",
    "cal_object": "cascade of the calendar", "addressbook_acl": "cascade, and the grants the person holds elsewhere",
    "calendar_acl": "cascade, and the grants the person holds elsewhere",
    "photo_blob": "when no card points at it any more",
    "person_note": "cascade of the person", "interaction": "cascade of the person", "reminder": "cascade of the person",
    "person_tag": "cascade of the person", "relationship": "cascade of the person (both ends)",
    "special_date": "cascade of the person", "person_alias": "cascade of the person",
    "commitment": "cascade of the person", "photo_link": "cascade of the person",
    "event_person_link": "cascade of the person and of the calendar", "interaction_day": "cascade of the person",
    "device_token": "by person", "review_audit": "by scope (ids and counts of the person's review actions)", "change_log": "by collection", "export_state": "by collection and by scope",
    "sync_link": "by owner_scope", "sync_state": "cascade of the link", "sync_run": "cascade of the link",
    "sync_confirm": "cascade of the link",
    "sched_ledger": "by person and calendar", "sched_address": "by person", "sched_proposal": "by person and calendar",
    "sched_inbox": "by person", "import_record": "by collection scope and by the person's records",
    "import_undo": "by collection scope and by the person's records",
}
PIM_EXCLUDED = {
    "relation_type": "reference data (the vocabulary of kinships), no person in it",
    "import_run": "counts and a plan hash only, never a name or a text",
    "import_review": "opaque source keys and a reason code only, never a name or a text",
    "import_area": "a switch per area, no person in it",
}


def _pim_call(path: str, body: Dict[str, Any]) -> Dict[str, Any]:
    from . import pim_client as _pim
    if not _pim.configured():
        raise Skipped(PIM_ABSENT)
    try:
        return _pim.call_sync(_pim.system_actor(), "POST", path, body=body) or {}
    except HTTPException as e:
        if e.status_code == 404 and str(e.detail) == "pim.disabled":
            raise Skipped(PIM_OFF) from e
        raise Unreachable(f"eri-pim answered HTTP {e.status_code}") from e


def _pim_layer() -> Layer:
    """Contacts, notes, timeline, commitments, photo links, special dates, calendars and the plain-file mirror of every scope
    of the target. eri-pim does the deleting (it is the single writer of its schema and of the files); this asks."""
    def go(t: Target, dry: bool) -> int:
        d = _pim_call("/v1/pim/admin/erase-scope", {"scopes": t.scopes, "dry_run": dry})
        return int(d.get("removed", 0) or 0)
    return Layer("pim_contacts", ("user", "space"), lambda t: go(t, True), lambda t: go(t, False), external=True)


# ── the registry tombstone ───────────────────────────────────────────────────

def _tombstone_layer() -> Layer:
    def erase(t: Target) -> int:
        n = 0
        for s in t.scopes:
            n += _run("DELETE FROM brain_user_groups WHERE user_id = %s", (s,), False)
            n += _run("DELETE FROM brain_scope_grants WHERE subject = %s OR object = %s", (s, s), False)
            n += _run("DELETE FROM brain_user_services WHERE user_id = %s", (s,), False)
            n += _run("DELETE FROM brain_space_members WHERE user_id = %s", (s,), False)
            n += _run("DELETE FROM brain_project_members WHERE user_id = %s", (s,), False)
            n += _run("UPDATE brain_users SET display_name = %s, emails = '{}', persona_prompt = NULL, "
                      "assistant_name = NULL, active = false, is_admin = false WHERE user_id = %s", ("[erased]", s), False)
            _run("INSERT INTO brain_settings(key, value) VALUES (%s, jsonb_build_object('erased', true, 'kind', %s::text)) "
                 "ON CONFLICT (key) DO UPDATE SET updated_at = now()", (ERASED_KEY + s, t.kind), False)
        return n
    # counted as the registry/membership rows that would change, never 0 for a person who exists
    return Layer("registry", ("user", "space"),
                 lambda t: _run("SELECT count(*) FROM brain_users WHERE user_id = ANY(%s)", (t.scopes,), True), erase)


_USER_KEYED = ("user_id = ANY(%s)")

_PROJECTS_OF = "(SELECT id FROM brain_projects WHERE space_id = ANY(%s))"
_PAGES_OF = "(SELECT id FROM wiki_pages WHERE space = ANY(%s))"


def _space_content_layer() -> Layer:
    """What lives IN a space rather than under a scope: its projects with their tickets, comments, links, events,
    attachments and goals (the database cascades from the ticket and the project), the project documents and decisions,
    its wiki, and the space row itself. A person's PERSONAL space (`personal:<id>`) is theirs; a work space is only
    reached after `delete_space` has removed its projects (it refuses while any exist), so its wiki and documents are
    what is left. Selectors take the space ids, never a scope."""
    stmts = [("brain_tickets", f"project_id IN {_PROJECTS_OF}"),
             ("brain_project_docs", f"project_id IN {_PROJECTS_OF}"),
             ("brain_projects", "space_id = ANY(%s)"),
             ("wiki_links", f"src IN {_PAGES_OF}"),
             ("wiki_page_versions", f"page_id IN {_PAGES_OF}"),
             ("wiki_pages", "space = ANY(%s)"),
             ("wiki_wikis", "space = ANY(%s)"),
             ("brain_spaces", "id = ANY(%s)")]
    return _stmt_layer("space_content", stmts, kinds=("user", "space"), params=lambda t: (t.space_ids,))


def layers() -> List[Layer]:
    """Derived first, raw `mem0_memories` and the tombstone last. A new table with a `user_id` goes HERE (or on
    EXCLUDED, with the reason): tests/test_erase.py fails when a migration adds one that is neither."""
    return [
        _graph_cache_layer(),
        _stmt_layer("graph_aux", [("doc_graph_cache", _USER_KEYED), ("graph_node_seen", _USER_KEYED),
                                  ("graph_exclusions", "scope = ANY(%s)")]),
        _graph_files_layer(),
        _rag_layer(),
        _assist_layer(),
        _pim_layer(),
        _stmt_layer("capture", [("capture_events", _USER_KEYED), ("capture_sessions", _USER_KEYED)]),
        _stmt_layer("phone_sms", [("brain_phone_sms", _USER_KEYED)]),
        _stmt_layer("people_summary", [("people_summary", _USER_KEYED)]),
        _stmt_layer("insights", [("insight_dismissals", _USER_KEYED), ("brain_insights", _USER_KEYED)]),
        _stmt_layer("proposals", [("memory_proposals", _USER_KEYED), ("memory_extract_queue", _USER_KEYED)]),
        _stmt_layer("notes", [("brain_notes", "owner = ANY(%s)"), ("brain_notes_backend", _USER_KEYED)]),
        _stmt_layer("google", [
            ("brain_google_events", "account_id IN (SELECT id FROM brain_google_accounts WHERE user_id = ANY(%s))"),
            ("brain_google_pushed", "account_id IN (SELECT id FROM brain_google_accounts WHERE user_id = ANY(%s))"),
            ("brain_google_links", "account_id IN (SELECT id FROM brain_google_accounts WHERE user_id = ANY(%s))"),
            ("brain_google_conflicts", "account_id IN (SELECT id FROM brain_google_accounts WHERE user_id = ANY(%s))"),
            ("brain_google_drive_folders", _USER_KEYED), ("brain_google_calendars", _USER_KEYED), ("brain_google_oauth_states", _USER_KEYED),
            ("brain_google_accounts", _USER_KEYED)], kinds=("user",)),
        _stmt_layer("microsoft", [("brain_microsoft_oauth_states", _USER_KEYED), ("brain_microsoft_accounts", _USER_KEYED)],
                    kinds=("user",)),
        _stmt_layer("sync_identities", [("brain_sync_identities", _USER_KEYED)], kinds=("user",)),
        _stmt_layer("second_factor", [("user_second_factor", _USER_KEYED)], kinds=("user",)),
        _space_content_layer(),
        _stmt_layer("settings", [("brain_settings", "split_part(key, ':', 2) = ANY(%s) AND key NOT LIKE 'erased:%%'")]),
        _access_layer(),
        _history_layer(),
        _memories_layer(),
        _tombstone_layer(),
    ]


#: Tables that carry a `user_id` and are deliberately NOT erased by a layer, with the reason (the coverage test).
EXCLUDED: Dict[str, str] = {
    "brain_users": "the registry row stays as a tombstone (tombstone layer): the id must not be re-registered",
    "brain_user_groups": "removed by the tombstone layer",
    "brain_user_services": "removed by the tombstone layer",
    "brain_space_members": "removed by the tombstone layer",
    "brain_project_members": "removed by the tombstone layer",
    "ingest_tombstones": "eri-rag-api: removed with the scope's documents (erase-scope)",
    "ingest_source_status": "eri-rag-api: removed with the scope's documents (erase-scope)",
    "distill_candidates": "eri-rag-api: removed with the scope's documents (erase-scope)",
    "brain_sync_identities": "layer sync_identities",
}

NOT_ERASED_BASE = [
    BACKUP_NOTE,
    "Contributions the person made to a SHARED scope (family, a project): they belong to that scope and are kept",
    "Contacts, notes and the timeline of people kept in eri-pim are removed here (the person's own address books, calendars "
    "and the plain-file mirror). Contact cards ABOUT the person that live in somebody else's address book belong to that "
    "person and are kept",
    "The Nextcloud/Paperless/AFFiNE sources themselves and any old CRM that is still installed: erase them in those "
    "applications; the index built from them is removed here",
    "Nextcloud calendars mirrored from a Google account are removed by their own worker",
    "Audit-log entries that name the person (administration and space audit) and tickets or comments they wrote in a work "
    "space they did not own: those belong to the space",
    "Work-space chats are keyed by their author and space in brain-assist; those of the person are removed with the person's "
    "own stores, not by space id",
]


# ── resolution of the target ─────────────────────────────────────────────────

def _err(status: int, code: str, msg: str) -> HTTPException:
    return HTTPException(status, msg, headers={"X-Error-Code": code})


def resolve_target(kind: str, ident: str, scope: str = "", for_export: bool = False, space_id: str = "") -> Target:
    kind = (kind or "").strip().lower()
    ident = _lc(ident)
    if kind not in ("user", "space", "project"):
        raise _err(422, "erase.kind", "kind must be user, space or project")
    reg = registry()
    users = reg["users"]
    if kind == "project":
        sc = _lc(scope)
        if not (ID_RE.match(sc) and SLUG_RE.match(ident)):
            raise _err(422, "erase.id", "project needs `scope` (its space or personal scope) and a plain slug as `id`")
        if sc not in users:
            raise _err(404, "erase.unknown", f"scope '{sc}' not found")
        return Target("project", ident, [sc], slug=ident)
    if not ID_RE.match(ident):
        raise _err(422, "erase.id", "id is not a plain identifier")
    d = users.get(ident)
    if d is None:
        raise _err(404, "erase.unknown", f"'{ident}' not found")
    if kind == "user":
        if _own.is_space_scope(reg, ident):
            raise _err(422, "erase.space_scope", "that is a workspace scope: erase it with kind=space")
        if d.get("kind") != "human":
            raise _err(422, "erase.not_a_person", "only a person (kind=human) is erased this way; shared scopes and "
                                                  "agents are handled by hand")
        if not for_export and (ident == reg["primary"] or d.get("is_primary")):
            raise _err(422, "erase.primary", "the primary user cannot be erased")
        agents = _own.owned_agents(reg, ident)
        # an owner's agents may be inactive already: owned_agents lists active ones only
        agents = sorted(set(agents) | {u for u, x in users.items()
                                       if x.get("kind") == "agent" and _lc(x.get("owner_id") or "") == ident})
        return Target("user", ident, [ident] + agents, person=ident, space_ids=[f"personal:{ident}"])
    # space: the work scope and its agent scope
    if not _own.is_work(reg, ident):
        raise _err(422, "erase.not_a_space", "that id is not a workspace scope")
    sid = (space_id or "").strip()
    if sid:
        # The id names the CONTENT that goes (projects, tickets, wiki): it must be a work space's id and, while the row
        # exists, the one of THIS scope. Never `personal:<someone>` or another space's id.
        if not SPACE_ID_RE.match(sid):
            raise _err(422, "erase.space_id", "space_id must be a work space id (ws_...)")
        row = _space_ids_of_row(sid)
        if row is not None and row != ident:
            raise _err(422, "erase.space_mismatch", "that space belongs to another scope")
    return Target("space", ident, [ident, _own.work_agent_scope(ident)],
                  space_ids=[sid] if sid else _space_ids_of(ident))


def _space_ids_of_row(space_id: str) -> Optional[str]:
    """The scope a `brain_spaces` row belongs to, or None when the row is gone (a space that was already deleted)."""
    try:
        conn = get_pg_conn()
        try:
            with conn, conn.cursor() as cur:
                cur.execute("SELECT scope_id FROM brain_spaces WHERE id = %s", (space_id,))
                r = cur.fetchone()
                return r[0] if r else None
        finally:
            conn.close()
    except Exception:  # noqa: BLE001
        return None


def _space_ids_of(scope_id: str) -> List[str]:
    """The `brain_spaces` row of a work scope, while it still exists (after `delete_space` it does not)."""
    try:
        conn = get_pg_conn()
        try:
            with conn, conn.cursor() as cur:
                cur.execute("SELECT id FROM brain_spaces WHERE scope_id = %s", (scope_id,))
                return [r[0] for r in cur.fetchall()]
        finally:
            conn.close()
    except Exception:  # noqa: BLE001 - tables of an install that never created a space
        return []


def _precondition(t: Target) -> None:
    """A live erase needs the target to be already gone from the day-to-day (deactivated / deleted)."""
    if t.kind not in ("user", "space"):
        return
    conn = get_pg_conn()                 # straight from the table: the 60 s registry cache must not decide this
    try:
        with conn, conn.cursor() as cur:
            cur.execute("SELECT active FROM brain_users WHERE user_id = %s", (t.id,))
            row = cur.fetchone()
    finally:
        conn.close()
    if row is None:
        raise _err(404, "erase.unknown", f"'{t.id}' not found")
    if row[0]:
        raise _err(409, "erase.still_active",
                   "deactivate it first (DELETE /v1/users/{id}, or delete the space); erasing is a second, "
                   "deliberate step")


# ── the run ──────────────────────────────────────────────────────────────────

def _audit_row(actor: str, via: str, target: str, action: str, detail: Dict[str, Any]) -> None:
    """Unconditional (unlike audit._audit, which skips an action on oneself): an erase is always recorded.
    Layer names and counts only."""
    from .audit import _ensure_audit_table
    _ensure_audit_table()
    conn = get_pg_conn()
    try:
        with conn, conn.cursor() as cur:
            cur.execute("INSERT INTO brain_admin_audit(actor,via,target,action,detail) VALUES(%s,%s,%s,%s,%s)",
                        (actor, via, target, action, json.dumps(detail, sort_keys=True)))
    finally:
        conn.close()


def run(t: Target, live: bool, actor: str = "system", via: str = "") -> Dict[str, Any]:
    """The report of a dry run (`live=False`) or the erase itself. Never raises for an unreachable external layer:
    it stops before the raw rows and returns `status: partial`."""
    todo = [l for l in layers() if t.kind in l.kinds]
    report: Dict[str, Any] = {"target": {"kind": t.kind, "id": t.id, "scopes": t.scopes,
                                         **({"project": t.slug} if t.slug else {})},
                              "mode": "live" if live else "dry_run", "layers": {}, "failed": {}, "skipped": {},
                              "not_erased": list(NOT_ERASED_BASE)}
    if not live:
        for l in todo:
            try:
                report["layers"][l.name] = l.count(t)
            except Skipped as e:
                report["layers"][l.name] = 0
                report["skipped"][l.name] = str(e)
                report["not_erased"].append(str(e))
            except Unreachable as e:
                report["layers"][l.name] = None
                report["failed"][l.name] = str(e)
        report["status"] = "dry_run"
        _audit_row(actor, via, t.id, "erase.dry_run", {"kind": t.kind, "layers": report["layers"]})
        return report

    _audit_row(actor, via, t.id, "erase.begin", {"kind": t.kind, "layers": [l.name for l in todo]})
    layer_fns = [(l.name, (lambda _ref, _l=l: _l.erase(t))) for l in todo]
    # Derived copies first, raw rows last, the tombstone after everything. A failing layer is recorded and the walk goes on
    # (each layer is idempotent): only the tombstone waits for a clean run, so a repeat finds the target and finishes.
    for name, fn in layer_fns:
        if name == "registry" and report["failed"]:
            continue
        try:
            report["layers"].update(_ret.purge_layers(None, [(name, fn)]))
        except Skipped as e:
            report["layers"][name] = 0
            report["skipped"][name] = str(e)
            report["not_erased"].append(str(e))
        except Unreachable as e:
            report["failed"][name] = str(e)
        except Exception as e:             # noqa: BLE001 - a layer that fails stops the raw rows from going
            report["failed"][name] = type(e).__name__
            log.warning("erase: layer %s failed (%s)", name, type(e).__name__)
    report["status"] = "erased" if not report["failed"] else "partial"
    if report["failed"]:
        report["not_erased"].append("Layers that did not finish are listed in `failed`; the registry tombstone was held "
                                    "back so the same request can be repeated")
    _audit_row(actor, via, t.id, "erase.done" if not report["failed"] else "erase.partial",
               {"kind": t.kind, "layers": report["layers"], "failed": sorted(report["failed"])})
    log.info("erase: kind=%s status=%s layers=%s", t.kind, report["status"],
             ",".join(f"{k}={v}" for k, v in sorted(report["layers"].items())))
    return report


# ── routes ───────────────────────────────────────────────────────────────────

class EraseIn(BaseModel):
    kind: str = Field(min_length=1, max_length=16)
    id: str = Field(min_length=1, max_length=96)
    scope: str = ""
    confirm: str = ""                 # the exact id: absent or different = dry run
    space_id: str = ""                # kind=space of a space that is already deleted: its `ws_...` id (content to remove)


@router.post("/v1/admin/erase")
def erase(req: EraseIn, act=Depends(admin_only)):
    """Dry run unless `confirm` equals `id`. Administrators only, never through «configura come» or a service token."""
    if getattr(act, "impersonator", ""):
        raise _err(403, "erase.impersonation", "not available while acting as somebody else")
    t = resolve_target(req.kind, req.id, req.scope, space_id=req.space_id.strip())
    live = bool(req.confirm) and _lc(req.confirm) == _lc(req.id)
    if req.confirm and not live:
        raise _err(422, "erase.confirm_mismatch", "`confirm` must be the exact id of the target; leave it out for a dry run")
    if live:
        _precondition(t)
    return run(t, live, actor=act.user_id, via=act.via)


@router.get("/v1/internal/erased-users")
def erased_users(act=Depends(require_service)):
    """Ids that were erased: eri-brain-ingest removes their Markdown mirror (it owns that volume)."""
    conn = get_pg_conn()
    try:
        with conn, conn.cursor() as cur:
            cur.execute("SELECT substr(key, %s) FROM brain_settings WHERE key LIKE %s", (len(ERASED_KEY) + 1, ERASED_KEY + "%"))
            return {"users": sorted(r[0] for r in cur.fetchall() if ID_RE.match(r[0] or ""))}
    finally:
        conn.close()


def erase_deleted_space(scope_id: str, actor: str = "system", space_id: str = "") -> Dict[str, Any]:
    """`delete_space` must not leave the space's memories behind: called right after the rows are removed."""
    t = Target("space", _lc(scope_id), [_lc(scope_id), _own.work_agent_scope(_lc(scope_id))],
               space_ids=[space_id] if SPACE_ID_RE.match(space_id or "") else [])
    return run(t, True, actor=actor or "system", via="delete_space")


# ── purge ONE source from the document index (a frozen copy of a service that is gone) ─────────────────────────────

SOURCE_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,79}$")


def purge_source(source: str, user_id: str = "", live: bool = False, actor: str = "system", via: str = "") -> Dict[str, Any]:
    """Count (`live=False`) or remove every indexed document of `source` (all users, or `user_id`), through eri-rag-api. Counts
    only, in the answer and in the audit rows (`rag.purge_source.*`): never a title or a document id."""
    src, user = (source or "").strip().lower(), (user_id or "").strip().lower()
    if not SOURCE_RE.match(src):
        raise _err(422, "purge.source", "source must be a plain identifier")
    if user and not ID_RE.match(user):
        raise _err(422, "purge.user", "user_id must be a plain identifier")
    target = f"{src}@{user or '*'}"
    if live:
        _audit_row(actor, via, target, "rag.purge_source.begin", {"source": src, "user": user or "*"})
    try:
        d = _call(RAG_API, "/v1/admin/purge-source", _REST_H,
                  {"source": src, "user_id": user, "dry_run": not live}, "the document index")
    except Unreachable as e:
        if live:
            _audit_row(actor, via, target, "rag.purge_source.failed", {"source": src, "error": "unreachable"})
        raise _err(502, "purge.unreachable", str(e)) from e
    report = {"source": src, "user_id": user, "mode": "live" if live else "dry_run", "counts": d.get("counts") or {},
              "removed": int(d.get("removed", 0) or 0),
              "not_removed": [
                  "the Markdown mirror of the source under the ingest volume (markdown/<source>/): the ingest container "
                  "owns it, remove the folder by hand (docs/operate/rag-purge-source.md)",
                  "documents that were deleted on purpose (their tombstones are kept so they do not come back)",
                  BACKUP_NOTE]}
    _audit_row(actor, via, target, "rag.purge_source.done" if live else "rag.purge_source.dry_run",
               {"source": src, "user": user or "*", "counts": report["counts"]})
    log.info("rag purge-source: source=%s mode=%s removed=%s", src, report["mode"], report["removed"])
    return report


class PurgeSourceIn(BaseModel):
    source: str = Field(min_length=1, max_length=80)
    user_id: str = Field(default="", max_length=64)
    confirm: str = ""                 # the exact source name: absent = dry run


@router.post("/v1/admin/rag/purge-source")
def rag_purge_source(req: PurgeSourceIn, act=Depends(admin_only)):
    """Dry run unless `confirm` equals `source`. Administrators only, never through «configura come» or a service token."""
    if getattr(act, "impersonator", ""):
        raise _err(403, "purge.impersonation", "not available while acting as somebody else")
    live = bool(req.confirm) and req.confirm.strip().lower() == req.source.strip().lower()
    if req.confirm and not live:
        raise _err(422, "purge.confirm_mismatch", "`confirm` must be the exact source name; leave it out for a dry run")
    return purge_source(req.source, req.user_id, live, actor=act.user_id, via=act.via)
