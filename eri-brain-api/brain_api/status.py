# SPDX-License-Identifier: MPL-2.0
"""Liveness and instance description (/health, /v1/about)."""

from fastapi import APIRouter
from brain_core import categories as _categories
from brain_core.auth import actor as _actor
from brain_core.auth.deps import current_actor
from . import legacy_feeds as _legacy
from .config import BRAIN_DISPLAY_NAME, ERI_SOURCE_URL
from .identity import known_users

router = APIRouter()

@router.get("/health")
def health(): return {"status":"ok"}

def _caller_proved_identity() -> bool:
    """True only for a caller that PRESENTED a credential (token, OIDC identity). The anonymous
    LAN fallback of `REST_AUTH_MODE=log` does not count: /v1/about is a public route and must not
    hand the list of registered people to whoever can reach the port (SPEC §788)."""
    try:
        return current_actor().via != _actor.VIA_LAN
    except Exception:  # noqa: BLE001 - no context / refused: anonymous
        return False


@router.get("/v1/about")
def about():
    """Self-description so any AI model can learn how to use this brain."""
    doc = _about_doc()
    # The finance and health feeds are listed only while this process serves them (legacy_feeds).
    if _legacy.enabled("finance"):
        doc["endpoints"]["GET /v1/finance/overview"] = "net worth and per-account balances, live from Wealthfolio (not the weekly RAG snapshot)"
    if _legacy.enabled("health"):
        doc["endpoints"]["GET /v1/health/wearables"] = "recovery and sleep scores with their components, live from Open-Wearables"
    return doc


def _about_doc():
    return {
        "name": BRAIN_DISPLAY_NAME,
        "license": "MPL-2.0",
        "source": ERI_SOURCE_URL,
        "owner_users": sorted(known_users()) if _caller_proved_identity() else [],
        "description": (
            "Personal long-term memory (mem0 + pgvector) and document RAG, "
            "one archive per registered user plus the shared scope. "
            "Memories are short personal facts (preferences, decisions, "
            "relationships, finances). Documents (Paperless, Nextcloud, AFFiNE) are "
            "chunked and embedded in the eri-rag-api. Coding sessions are stored "
            "verbatim as memories with metadata.type='coding_session'."
        ),
        "conventions": {
            "user_id": "lowercase id from the registry; the shared scope holds household facts",
            "metadata.tags": "list of lowercase keywords, e.g. ['mortgage','insurance']",
            "metadata.category": "one broad bucket of this install's list (ERI_CATEGORIES, see GET /v1/capabilities): " + " | ".join(_categories.categories()),
            "metadata.project": "project slug — must match a slug in GET /v1/projects/",
            "metadata.type": "'coding_session' for session logs; absent for normal memories",
            "metadata.source_ui": "which client wrote it: claude | openwebui | librechat | claude-code | api",
        },
        "endpoints": {
            "POST /v1/memories/": "add memory (messages, user_id, tags, category, project, infer)",
            "POST /v1/memories/search/": "semantic search (query, user_id, limit, tags/category/project/type filters)",
            "GET /v1/memories/": "list all (user_id, optional category/project/type)",
            "PATCH|DELETE /v1/memories/{id}": "update/delete one memory",
            "POST /v1/sessions/": "log a coding session (project, summary, decisions, files_changed, next_steps)",
            "GET /v1/sessions/": "list coding sessions (user_id, optional project)",
            "POST /v1/journal/": "add an episodic journal entry (text, date, tags) — 'what happened'",
            "GET /v1/journal/": "list journal entries (user_id, date_from, date_to)",
            "POST /v1/ask": "UNIFIED retrieval — one query fanned across memories, journal, coding sessions, documents (RAG incl. SiYuan), knowledge, tasks and the live CalDAV calendar (questions naming a date range — 'this week', 'tomorrow' — get the actual events, not documents that merely look calendar-ish). Prefer this for questions.",
            "POST /v1/memories/supersede-sweep": "collapse single-valued facts that have more than one live value (dry_run=true by default: shows what it would keep and retire, with ids)",
            "POST /v1/memories/fact-key": "reassign memories to different fact_keys — the other half of disambiguation: 'these are NOT the same fact, split them'",
            "GET /v1/location/current": "last known GPS position, with how old it is (live passthrough to Dawarich)",
            "GET /v1/location/points": "GPS track between two dates; user_id=family = only places both profiles were together",
            "GET /v1/graph/snapshot": "precomputed typed knowledge graph (LLM entities+relations, Kuzu-backed); refresh=true to rebuild",
            "GET /v1/graph/": "legacy regex co-occurrence graph (debug only)",
            "GET /v1/projects/": "list project registry (slug, name, forgejo/github url)",
            "POST /v1/projects/": "register a new project",
            "GET /v1/projects/{slug}": "get one project",
            "PATCH /v1/projects/{slug}": "update a project",
            "DELETE /v1/projects/{slug}": "remove a project",
        },
    }
