# SPDX-License-Identifier: MPL-2.0
import json
import os
import re
from typing import Optional
import httpx
from fastmcp import FastMCP
from fastmcp.server.dependencies import get_access_token
from brain_auth import safe_id, quote_segment, token_scopes, token_writable, effective_user, effective_writer, caller_person, caller_label
from brain_oauth import build_auth, register_oauth_routes
from mcp_factory import ToolRegistry
import compat_env

ERI_BRAIN_API_URL = compat_env.get("ERI_BRAIN_API_URL", "MEM0_API_URL", "MEM0_API", default="http://eri-brain-api:8050") # compat:old-name
RAG_API  = os.getenv("RAG_API_URL",  "http://eri-rag-api:8771")

# ── Identità: una sola sorgente per i default ───────────────────────────────
# Il nome dell'autore era cablato tredici volte come default di parametro MCP,
# il che rendeva questo server inservibile a chiunque altro. Il ripiego e'
# neutro ("owner"): un deployment esistente imposta BRAIN_DEFAULT_USER.
# BRAIN_SHARED_SCOPE è la stessa variabile con cui eri-brain-api semina il registro:
# non è il nome di una persona ma il contenitore condiviso descritto in
# packages/brain_core/scopes/README.md.
DEFAULT_USER = (os.getenv("BRAIN_DEFAULT_USER") or "owner").strip().lower()
SHARED_SCOPE = (os.getenv("BRAIN_SHARED_SCOPE") or "family").strip().lower()

# Internal service token for the REST APIs (REST_AUTH_MODE on eri-brain-api/rag-api)
_REST_H = ({"Authorization": f"Bearer {os.getenv('BRAIN_REST_TOKEN', '')}"}
           if os.getenv("BRAIN_REST_TOKEN") else {})

# Nome dell'impianto e del server MCP: erano cablati sul server dell'autore.
# MCP_SERVER_NAME cambia il prefisso con cui i client mostrano gli strumenti:
# un impianto esistente lo fissa per non disorientare i client già collegati.
BRAIN_DISPLAY_NAME = (os.getenv("BRAIN_DISPLAY_NAME") or "ERI Brain").strip()
MCP_SERVER_NAME = (os.getenv("MCP_SERVER_NAME") or "second-brain").strip()


# ── Owner-only tools (multi-user audit 2026-10-11, finding 7) ───────────────
# Some layers are not user-scoped at all: the project registry and the SiYuan
# wiki run on the owner's global credentials, and eri-brain-api serves
# them through this server's `all` service token. They are the owner's data,
# so their tools are gated here: a caller whose PRIMARY scope is in
# BRAIN_MCP_OWNERS (comma-separated, default: the deployment's default user)
# or a service token with scope `all`. Other people get a clear refusal; the
# user-scoped tools (memories, journal, documents, CRM, location) keep working
# for them, clamped to their own scopes by effective_user().
BRAIN_MCP_OWNERS = {
    o.strip().lower()
    for o in (os.getenv("BRAIN_MCP_OWNERS") or DEFAULT_USER).split(",")
    if o.strip()
}


def _caller_primary(scopes: list) -> str:
    """The caller's own person (see brain_auth.caller_person): never the `primary` the
    verify answers, which is the installation owner on every token."""
    return caller_person() or (scopes[0] if scopes else "")


def _require_owner() -> None:
    """Raise PermissionError unless the caller is an owner (or `all`)."""
    scopes = token_scopes() or []
    if "all" in scopes:
        return
    if scopes and _caller_primary(scopes) in BRAIN_MCP_OWNERS:
        return
    raise PermissionError("this tool is restricted to the owner of the deployment")


async def _owned_by_scope(c: httpx.AsyncClient, memory_id: str) -> bool:
    """For scoped tokens: only allow changing memories owned by a scope the
    token may WRITE (its person, its groups, its agents). Not a `reader`
    grant, and not the shared scope for whoever is not a member of it."""
    try:
        memory_id = safe_id(memory_id, "memory id")
    except ValueError:
        return False
    scopes = token_scopes() or []
    if "all" in scopes:
        return True
    writable = token_writable() or []
    if not writable:
        return False
    r = await c.get(f"{ERI_BRAIN_API_URL}/v1/memories/{memory_id}")
    if r.status_code != 200:
        return False
    owner = (r.json().get("user_id") or "").lower()
    return owner in writable

# Registry view (users + shared memberships), cached 60s — drives the dynamic
# shared-scope merge that used to be a hardcoded append of the shared id.
_reg_cache = {"exp": 0.0, "shared": {}, "kinds": {}}

async def _registry(c: httpx.AsyncClient) -> dict:
    import time as _t
    if _t.time() < _reg_cache["exp"]:
        return _reg_cache
    try:
        r = await c.get(f"{ERI_BRAIN_API_URL}/v1/users/?active=true")
        r.raise_for_status()
        rows = r.json().get("results", [])
        _reg_cache.update({
            "exp": _t.time() + 60,
            "shared": {u["user_id"]: u.get("memberships", []) for u in rows},
            "kinds": {u["user_id"]: u.get("kind", "human") for u in rows}})
    except Exception:
        _reg_cache["exp"] = _t.time() + 10   # brief negative cache, keep stale data
        if not _reg_cache["shared"]:
            # Ripiego minimo quando il registro non risponde e la cache è vuota:
            # solo l'utente predefinito e il contenitore condiviso. Prima qui
            # c'era un elenco di persone reali; sostituirlo con una regola
            # restringe la visibilità nel percorso degradato invece di
            # allargarla, che è il verso giusto in cui sbagliare (vedi
            # packages/brain_core/scopes/README.md, «l'isolamento è il default»).
            _reg_cache["shared"] = {DEFAULT_USER: [SHARED_SCOPE]}
            _reg_cache["kinds"] = {SHARED_SCOPE: "shared"}
    return _reg_cache

async def _merge_users(c: httpx.AsyncClient, user_id: str, include_shared: bool) -> list:
    if not include_shared:
        return [user_id]
    reg = await _registry(c)
    allowed = token_scopes() or []
    # the registry describes the REQUESTED person; the token decides what is readable
    return [user_id] + [s for s in reg["shared"].get(user_id, [])
                        if s != user_id and ("all" in allowed or s in allowed)]

async def _is_shared_kind(c: httpx.AsyncClient, uid: str) -> bool:
    return (await _registry(c))["kinds"].get(uid) == "shared"

# The memory category list: ONE install setting, ERI_CATEGORIES (comma-separated lowercase words; unset = five generic
# buckets). The same rules as packages/brain_core/categories.py, copied here because this image does not ship
# brain_core; tests/test_categories_parity.py keeps the two identical.
_DEFAULT_CATEGORIES = ("personal", "work", "health", "finance", "travel")


def _categories_list() -> list:
    out: list = []
    for part in (os.getenv("ERI_CATEGORIES", "") or "").replace(";", ",").split(","):
        w = part.strip().lower()
        if w and re.match(r"^[a-z0-9][a-z0-9_-]{0,31}$", w) and w not in out:
            out.append(w)
        if len(out) >= 24:
            break
    return out or list(_DEFAULT_CATEGORIES)


CATEGORIES_TEXT = " | ".join(_categories_list())

BRAIN_GUIDE = f"""\
# {BRAIN_DISPLAY_NAME} — how to use it

This is the persistent second brain of the people registered in it. Each of
them has their own archive, keyed by `user_id` ('{DEFAULT_USER}' is the default
when the caller does not say); `list_documents` and the registry know the rest.
It has three layers:

1. MEMORIES (mem0 + pgvector) — short personal facts: preferences, decisions,
   goals, relationships, finances, hardware, ongoing projects. Search them with
   `search_memories` at the START of a conversation to get context, and store
   new facts with `add_memory` whenever the user shares something durable.
2. DOCUMENTS (RAG) — every file the user owns, auto-ingested from Paperless
   (scanned mail/contracts), Nextcloud (personal files: pdf, office, media)
   and AFFiNE (notes). Use `search_documents` for factual questions about
   contracts, invoices, insurance, receipts, notes. Use `get_document` to read
   a whole document once you found its doc_id. Search finds the most
   RELEVANT chunks, never all of them, and cannot count: for «how many …»
   use `count_documents`, for «the latest N / all documents from X» use
   `list_documents` with filters — exact answers from the index.
3. JOURNAL — the episodic/time layer: dated entries of what happened
   ("2026-06-11: visited the notary about the apartment"). Use
   `add_journal_entry` when the user tells you about events of their day or
   plans that happened; use `get_journal` with a date range to answer
   "what happened in May?" / "what did I do last week?". When the user sends a
   VOICE note about their day, use `add_journal_audio` (base64 audio) — it
   transcribes, logs, analyses (summary/mood/themes/people) and saves any
   durable facts to memory in one call.

4. PROJECT REGISTRY — canonical list of all projects, each linked to its
   Forgejo/GitHub repo. Before tagging a memory with project=, call
   `list_projects` to verify the slug exists. If the user mentions a new
   project, call `create_project` to register it first.
5. KNOWLEDGE (SiYuan wiki) — the personal/family brain-dump: longer notes,
   ideas, how-tos, reference material that doesn't fit the short-fact shape
   of a memory. Not user-scoped: owner-only (like the project registry),
   other users get a refusal. Use
   `search_knowledge` to find existing notes, `save_note` to create a new
   one, `append_note` to add to one you already found.
6. TASKS — life-admin and personal to-dos, separate from coding work (which
   lives in coding sessions / project docs on eri-coding). Each person's
   OWN task store (CalDAV on their Nextcloud, or their own Vikunja), the
   same lists as the ERI Task app. Use `list_task_projects` to see the task
   lists, `list_tasks` to see open items, `create_task` / `update_task` to
   manage them; ids are the short refs shown as [abc123].
7. CRM (Monica) — people and relationships: who someone is, how you know them,
   notes about them, reminders. Use `list_contacts` / `get_contact` to look up
   a person, `add_contact_note` / `log_interaction` to record something, and
   `create_reminder` for a follow-up. CRM contacts also surface in `ask_brain`.
8. LOCATION (phone GPS, e.g. via Dawarich; only when a location source is connected) — where the person is and has been. `where_am_i` for the
   current position, `where_was_i` for a date range. Unlike every other layer
   here these read the phone's GPS live, not the indexed archive.
   ALWAYS report how old the reading is: the phone does not track continuously,
   so "last known position" can mean hours ago. Saying "he is in X" when the
   fix is six hours old is a confident wrong answer, which is the worst kind.

Note: coding session logging (log_coding_session / recall_coding_sessions /
search_coding_sessions) has moved to the eri-coding MCP (port 8768).

Conventions:
- user_id is always lowercase; '{DEFAULT_USER}' is the default when none is
  given. '{SHARED_SCOPE}' is the shared container: it holds facts that belong
  to more than one person (the mortgage, the apartment, joint plans, the
  relationship itself). search_memories merges the shared results
  automatically; when STORING a fact that concerns the household rather than
  one person, write it with user_id='{SHARED_SCOPE}'. Never guess other ids;
  ask the user if unclear.
- category is one broad bucket of this install's list: {CATEGORIES_TEXT}.
- tags are short lowercase keywords (e.g. ['mortgage','insurance','warranty']).
- project is a slug from the project registry (list_projects). If the user
  mentions a new project not in the registry, call create_project first.
- source_ui identifies which app is writing: claude | claude-code | openwebui |
  librechat | api.

Strategy: memories answer "who is this person, what do they want"; documents
answer "what do their files say". When unsure which layer holds the answer,
use `ask_brain` — it searches every layer at once and merges the results.

Time matters: search hits show their date and recent facts are ranked higher.
When two memories conflict, trust the newer one — and fix the old one with
`update_memory` instead of adding a duplicate.
"""

INSTRUCTIONS = (
    f"Persistent second brain, one archive per registered user "
    f"(default user_id '{DEFAULT_USER}', shared scope '{SHARED_SCOPE}'). "
    "Two layers: personal memories (search_memories/add_memory) and document RAG "
    "(search_documents/get_document). Journal for episodic events (add_journal_entry/get_journal). "
    "Coding sessions are in the eri-coding MCP. "
    "Call how_this_brain_works for the full guide. Always search memories at "
    "conversation start; always pass source_ui identifying your client app when writing."
)

# The tools are declared here and registered on a FastMCP instance by build_server(): the auth mode and
# the public URL belong to a listener, not to the module, so one process can hold several (`eri-mcp`).
# `@tool("<module>")` names the optional module a tool needs (brain_core.modules): when the install does
# not have it the tool is not advertised.
_tool_registry = ToolRegistry()
tool = _tool_registry.tool


def build_server(mode=None, public_base_url=None, *, name=None, enabled=None) -> FastMCP:
    """A FastMCP with this server's tools. `mode`/`public_base_url`: the auth of THIS listener (default:
    AUTH_MODE / PUBLIC_BASE_URL of the process); `enabled(group)`: False leaves out a module's tools."""
    mcp = FastMCP(
        name or MCP_SERVER_NAME,
        auth=build_auth(BRAIN_DISPLAY_NAME, bearer_scopes=["brain"], mode=mode, public_base_url=public_base_url),
        instructions=INSTRUCTIONS,
    )
    register_oauth_routes(mcp, mode, public_base_url)
    _tool_registry.register(mcp, enabled)
    return mcp


def __getattr__(attr):
    """`server.mcp`: the server of the process-wide AUTH_MODE, built on first use (tests, `python server.py`)."""
    if attr == "mcp":
        mcp = build_server()
        globals()["mcp"] = mcp
        return mcp
    raise AttributeError(attr)


# ── Meta ───────────────────────────────────────────────────────────────────

@tool()
async def how_this_brain_works() -> str:
    """Full guide to this second brain: layers, conventions (user_ids, tags,
    categories, projects) and the recommended retrieval strategy. Call this
    once if you are new to this system."""
    return BRAIN_GUIDE

# ── Unified retrieval ──────────────────────────────────────────────────────

# What an empty search says. Part of the tool contract: the eval (scripts/eval) answers
# its canned empty searches with these same strings (tests/test_eval_ab.py pins it).
# Each one points at the OTHER layer: a small model that searched the wrong one reads
# the way out in the result instead of repeating the same search.
NO_MEMORIES = ("No relevant memories found. If the user asked about a file, invoice, "
               "letter or manual (not a fact about their life), try search_documents.")
NO_DOCUMENTS = ("No relevant documents found. If the user asked about their own life "
                "(preferences, people, plans, health), try search_memories.")

@tool()
async def ask_brain(query: str, user_id: str = DEFAULT_USER, limit: int = 12) -> str:
    """One-shot search across ALL layers of the brain at once: memories,
    journal, coding sessions, documents (incl. the SiYuan wiki), knowledge,
    open tasks (the caller's own task store) and the CALENDAR, merged and ranked (recent items
    boosted). Use this when you don't know which layer holds the answer — it's
    the best default for most questions.

    Ask calendar questions in the user's own words ("cosa ho questa settimana",
    "appuntamenti domani", "eventi a novembre"): the date range is resolved
    server-side and answered from the live calendar, exactly, instead of by
    similarity. Do NOT rewrite such a question into keywords — dropping "questa
    settimana" turns it back into a similarity search, which is what used to
    return documents merely named "calendar".

    Results cite their layer and id/doc_id so you can drill down with
    get_document or search_memories."""
    async with httpx.AsyncClient(headers=_REST_H, timeout=90) as c:
        r = await c.post(f"{ERI_BRAIN_API_URL}/v1/ask",
            json={"query": query, "user_id": effective_user(user_id), "limit": limit})
        r.raise_for_status()
        payload = r.json()
        results = payload.get("results", [])
        win = payload.get("calendar_window") or {}
        # SPEC §121: a count/total/«all» question gets a notice: the hits are partial
        notice = ((payload.get("notice") or {}).get("text") or "").strip()
        head = f"NOTE ({notice})\n\n" if notice else ""
        if not results:
            # «L'agenda è vuota» e «non ho capito che chiedevi dell'agenda» sono
            # due risposte diverse. Senza questa riga il modello riceve lo stesso
            # testo nei due casi, e nel secondo afferma con sicurezza il primo.
            if win:
                # Terza risposta distinta, per la stessa ragione delle prime
                # due: su una domanda retrospettiva il calendario è stato
                # filtrato per soggetto, quindi «nessun evento in quel range» è
                # falso — gli eventi c'erano, nessuno nominava il soggetto. Un
                # modello che riceve la frase generica conclude «non hai avuto
                # nessun impegno in un anno», che è esattamente il tipo di
                # affermazione sicura di sé che questo layer produceva.
                terms = win.get("terms") or []
                if terms:
                    return head + ("Nothing relevant found in any layer. Calendar checked for "
                            f"{win.get('start')} → {win.get('end')}, looking for "
                            f"{', '.join(terms)}: no event in that range mentions them "
                            "(other events may exist there).")
                return head + ("Nothing relevant found in any layer. Calendar checked for "
                        f"{win.get('start')} → {win.get('end')}: no events in that range.")
            return head + "Nothing relevant found in any layer."
        lines = []
        for h in results:
            meta = h.get("meta") or {}
            when = f" {h['date']}" if h.get("date") else ""
            if h["layer"] == "document":
                ref = f"doc_id: {meta.get('doc_id','?')}, {meta.get('source','?')}: {meta.get('title','?')}"
            elif h["layer"] == "calendar":
                # l'id di un evento è un UID CalDAV: illeggibile e inutile al
                # modello. Il calendario di provenienza, invece, distingue un
                # impegno di lavoro da un compleanno.
                ref = f"calendario: {meta.get('calendar','?')}"
            else:
                ref = f"id: {str(h.get('id','?'))}"
            shared = " [shared]" if h.get("user_id") not in ("", None, user_id) else ""
            lines.append(f"[{h['layer']}{shared}]{when} ({ref})\n{h['text'][:400]}")
        return head + "\n\n---\n\n".join(lines)

@tool()
async def explore_entity(name: str, user_id: str = DEFAULT_USER) -> str:
    """Explore a person, place, project, technology or concept in the semantic
    knowledge graph: who/what it is connected to (typed relations) and the
    memories that mention it. Use when you want the RELATIONSHIPS around an
    entity rather than a flat search — e.g. 'explore_entity("<a person>")'
    shows everything linked to them, then drill down with search_memories."""
    async with httpx.AsyncClient(headers=_REST_H, timeout=60) as c:
        r = await c.get(f"{ERI_BRAIN_API_URL}/v1/graph/entity/{quote_segment(name, 'entity name')}",
                        params={"user_id": effective_user(user_id)})
        r.raise_for_status()
        d = r.json()
    ent = d.get("entity")
    if not ent:
        return f"No entity matching '{name}' in the graph. Try a shorter or different name."
    lines = [f"{ent['name']} ({ent['type']}, {ent['mentions']} mentions)"]
    if d.get("matches"):
        lines.append("Other matches: " + ", ".join(m["name"] for m in d["matches"]))
    if d.get("neighbors"):
        lines.append("\nConnections:")
        for n in d["neighbors"]:
            lines.append(f"- {ent['name']} —[{n['relation']}]→ {n['name']} ({n['type']}, w{n['weight']})")
    if d.get("memories"):
        lines.append("\nMemories mentioning it:")
        for m in d["memories"]:
            lines.append(f"- (id: {m['id']}) {m['text'][:200]}")
    return "\n".join(lines)

# ── Memory tools (mem0) ────────────────────────────────────────────────────

@tool()
async def add_memory(content: str, user_id: str = DEFAULT_USER, source_ui: str = "unknown",
                     tags: Optional[list] = None, category: str = "",
                     project: str = "") -> str:
    """Store a persistent personal memory: preferences, decisions, goals, important facts.
    Optionally classify it: category (one of this install's list, see how_this_brain_works),
    tags (lowercase keywords), project (slug, for project-scoped facts)."""
    async with httpx.AsyncClient(headers=_REST_H, timeout=60) as c:
        r = await c.post(f"{ERI_BRAIN_API_URL}/v1/memories/",
            json={"messages": [{"role": "user", "content": content}],
                  "user_id": effective_writer(user_id),
                  "tags": tags or [], "category": category or None, "project": project or None,
                  "metadata": {"source_ui": caller_label()}})
        r.raise_for_status()
        return _add_memory_reply(r.json())


def _add_memory_reply(data: dict) -> str:
    """The add_memory tool's answer from eri-brain-api's response.

    Zero memories written is NOT a success. Until 2026-09-09 that branch said
    "Memory processed.", the same string as a full success: add_memory stayed
    broken for weeks (the model's extraction lost its final brace) without
    anybody noticing. The failure now declares itself, with eri-brain-api's
    `extraction_error` when the extraction could not be parsed."""
    results = data.get("results", []) or []
    added   = [m.get("memory", "") for m in results if m.get("event") == "ADD"]
    updated = [m.get("memory", "") for m in results if m.get("event") == "UPDATE"]
    deleted = [m.get("memory", "") for m in results if m.get("event") == "DELETE"]
    parts = []
    if added:   parts.append(f"Stored: {', '.join(added)}")
    if updated: parts.append(f"Updated: {', '.join(updated)}")
    if deleted: parts.append(f"Removed: {', '.join(deleted)}")
    if parts:
        return " | ".join(parts)
    err = data.get("extraction_error")
    if err:
        return ("NOT SAVED: fact extraction failed and nothing was written to "
                f"memory ({err}). Retry, or rephrase the content more briefly.")
    return ("NOT SAVED: no memory was extracted from this content; the "
            "database did not change. If the fact must be kept, rephrase it as "
            "a declarative statement (subject + fact) and retry.")

@tool()
async def search_memories(query: str, user_id: str = DEFAULT_USER, limit: int = 10,
                          category: str = "", project: str = "",
                          tags: Optional[list] = None,
                          include_shared: bool = True) -> str:
    """Search the short personal facts the user told ERI or ERI learned: preferences, people, plans, health, habits, home. Use it FIRST for any question about the user's own life ("what does Anna order?", "when is Bob's birthday?"). Not for files: invoices, letters and manuals are in search_documents.

    Call at conversation start. One search per question: if it finds nothing, say so.
    Also searches the shared-scope memories unless include_shared=False.
    Optional filters: category, project, tags (any-match). Each hit shows its
    date — prefer recent facts when two memories conflict."""
    user_id = effective_user(user_id)
    lines = []
    async with httpx.AsyncClient(headers=_REST_H, timeout=60) as c:
        users = await _merge_users(c, user_id, include_shared)
        for uid in users:
            r = await c.post(f"{ERI_BRAIN_API_URL}/v1/memories/search/",
                json={"query": query, "user_id": uid, "limit": limit,
                      "category": category or None, "project": project or None,
                      "tags": tags or None})
            r.raise_for_status()
            results = r.json().get("results", r.json()) or []
            shared = " [shared]" if uid != user_id and await _is_shared_kind(c, uid) else ""
            for m in results:
                meta = m.get("metadata") or {}
                badges = " ".join(f"#{t}" for t in (meta.get("tags") or []))
                cat = f" [{meta['category']}]" if meta.get("category") else ""
                date = (m.get("updated_at") or m.get("created_at") or "")[:10]
                when = f" ({date})" if date else ""
                lines.append((m.get("score_boosted", m.get("score", 0)),
                    f"[{m.get('id','?')}]{cat}{shared}{when} {m.get('memory', str(m))} "
                    f"(score: {m.get('score',0):.2f}) {badges}".rstrip()))
    if not lines:
        return NO_MEMORIES
    lines.sort(key=lambda x: x[0], reverse=True)
    return "\n".join(l for _, l in lines[:limit])

@tool()
async def get_all_memories(user_id: str = DEFAULT_USER, category: str = "",
                           project: str = "") -> str:
    """List all stored personal memories for a user, optionally filtered by
    category or project."""
    user_id = effective_user(user_id)
    params = {"user_id": user_id}
    if category: params["category"] = category
    if project:  params["project"] = project
    async with httpx.AsyncClient(headers=_REST_H, timeout=60) as c:
        r = await c.get(f"{ERI_BRAIN_API_URL}/v1/memories/", params=params)
        r.raise_for_status()
        results = r.json().get("results", r.json())
        if not results:
            return "No memories stored yet."
        lines = [f"[{m.get('id','?')}] {m.get('memory', str(m))}" for m in results]
        return f"{len(results)} memories for '{user_id}':\n" + "\n".join(lines)

@tool()
async def update_memory(memory_id: str, new_content: str) -> str:
    """Rewrite an existing memory in place (e.g. a fact changed or was wrong).
    Prefer this over add_memory when correcting something already stored —
    it avoids contradictory duplicates. Get the id from search_memories."""
    memory_id = safe_id(memory_id, "memory id")
    async with httpx.AsyncClient(headers=_REST_H, timeout=30) as c:
        if not await _owned_by_scope(c, memory_id):
            return "Not allowed: this memory belongs to another user."
        r = await c.patch(f"{ERI_BRAIN_API_URL}/v1/memories/{memory_id}",
                          json={"memory": new_content})
        return "Updated." if r.status_code == 200 else f"Error {r.status_code}."

@tool()
async def delete_memory(memory_id: str) -> str:
    """Delete a specific personal memory by its ID."""
    memory_id = safe_id(memory_id, "memory id")
    async with httpx.AsyncClient(headers=_REST_H, timeout=30) as c:
        if not await _owned_by_scope(c, memory_id):
            return "Not allowed: this memory belongs to another user."
        r = await c.delete(f"{ERI_BRAIN_API_URL}/v1/memories/{memory_id}")
        return "Deleted." if r.status_code in (200, 204) else f"Error {r.status_code}."

# ── Journal (episodic / time layer) ────────────────────────────────────────

@tool()
async def add_journal_entry(text: str = "", date: str = "", tags: Optional[list] = None,
                            user_id: str = DEFAULT_USER, source_ui: str = "unknown",
                            content: str = "", metadata: Optional[dict] = None) -> str:
    """Record a dated episodic entry — something that HAPPENED (an event,
    appointment, milestone), as opposed to a timeless fact. date: YYYY-MM-DD,
    defaults to today. Stored verbatim. Use 'text' for the entry body;
    'content' is accepted as an alias of 'text'."""
    text = text or content
    # Some agents send metadata={"tags": [...]} — fold into tags
    if metadata and metadata.get("tags"):
        tags = list(set((tags or []) + metadata["tags"]))
    if not text:
        return "Error: provide the journal text in the 'text' parameter."
    async with httpx.AsyncClient(headers=_REST_H, timeout=60) as c:
        r = await c.post(f"{ERI_BRAIN_API_URL}/v1/journal/", json={
            "text": text, "date": date or None, "tags": tags or [],
            "user_id": effective_writer(user_id), "source_ui": caller_label()})
        r.raise_for_status()
        return f"Journal entry saved{f' for {date}' if date else ''}."

@tool()
async def add_journal_audio(audio_b64: str, filename: str = "diary.m4a",
                            date: str = "", user_id: str = DEFAULT_USER,
                            analyze: bool = True) -> str:
    """Log a spoken diary note. Pass base64-encoded audio (m4a/mp3/wav/ogg);
    it is transcribed (STT), stored verbatim in the journal, and (analyze=True)
    LLM-analysed — summary, mood, themes, people — with durable facts distilled
    into searchable memories. Use this when the user sends a voice note about
    their day. date: YYYY-MM-DD, defaults to today. Returns the transcript +
    analysis."""
    if not audio_b64:
        return "Error: provide base64 audio in 'audio_b64'."
    if len(audio_b64) > 25 * 1024 * 1024 // 3 * 4 + 8:        # ~25 MB of audio: the API refuses more anyway
        return "Error: the audio is too large (max about 25 MB)."
    async with httpx.AsyncClient(headers=_REST_H, timeout=240) as c:
        r = await c.post(f"{ERI_BRAIN_API_URL}/v1/journal/audio", json={
            "audio_b64": audio_b64, "filename": filename,
            "date": date or None, "user_id": effective_writer(user_id),
            "analyze": analyze})
        r.raise_for_status()
        d = r.json()
        a = d.get("analysis") or {}
        parts = [f"Diary logged for {d.get('date')}.",
                 f"Transcript: {d.get('transcript')}"]
        if a.get("summary"): parts.append(f"Summary: {a['summary']}")
        if a.get("mood"):    parts.append(f"Mood: {a['mood']}")
        if d.get("facts_stored"): parts.append(f"{d['facts_stored']} fact(s) saved to memory.")
        return "\n".join(parts)

@tool()
async def get_journal(date_from: str = "", date_to: str = "",
                      user_id: str = DEFAULT_USER, limit: int = 30,
                      include_shared: bool = True) -> str:
    """Read journal entries, newest first. Dates as YYYY-MM-DD. Use for
    questions like 'what happened last week / in May?'. Also merges the
    shared-scope entries unless include_shared=False."""
    uid = effective_user(user_id)
    base_params: dict = {}
    if date_from: base_params["date_from"] = date_from
    if date_to:   base_params["date_to"] = date_to
    all_entries = []
    async with httpx.AsyncClient(headers=_REST_H, timeout=30) as c:
        users = await _merge_users(c, uid, include_shared)
        for u in users:
            params = {**base_params, "user_id": u, "limit": limit}
            r = await c.get(f"{ERI_BRAIN_API_URL}/v1/journal/", params=params)
            r.raise_for_status()
            is_shared = u != uid and await _is_shared_kind(c, u)
            for e in r.json().get("results", []):
                date_key = (e.get("metadata") or {}).get("date") or e.get("created_at") or ""
                all_entries.append((date_key, is_shared, e))
    if not all_entries:
        return "No journal entries in this range."
    all_entries.sort(key=lambda x: x[0], reverse=True)
    lines = []
    for _, is_shared, e in all_entries[:limit]:
        prefix = "[shared] " if is_shared else ""
        lines.append(f"{prefix}{e.get('memory','')}")
    return "\n".join(lines)

# ── Localizzazione (Dawarich, dal vivo) ────────────────────────────────────
#
# Queste due rotte non leggono l'archivio RAG: eri-brain-api fa da passante verso
# Dawarich al momento della chiamata, con il token del profilo preso dal
# registro connettori. Per questo la localizzazione risponde anche quando
# l'ingest non ha nulla da importare — e in questo periodo non ha nulla,
# perche' il rilevamento delle soste sul telefono e' di fatto spento.

@tool("map")
async def where_am_i(user_id: str = DEFAULT_USER) -> str:
    """
    Where the person is right now, according to their phone's GPS (Dawarich).
    ALWAYS state how old the reading is when you use it: the phone does not
    track continuously, so the last known position can be hours old. Say
    "he was in X an hour ago", not "he is in X", unless the reading is recent.
    """
    async with httpx.AsyncClient(headers=_REST_H, timeout=30) as c:
        r = await c.get(f"{ERI_BRAIN_API_URL}/v1/location/current",
                        params={"user_id": _live_user(user_id)})
        if r.status_code in (404, 503):
            return "Location unavailable: no location source (phone or Dawarich connector) is configured for this profile."
        if r.status_code == 502:
            return "Location unavailable: the Dawarich server did not answer."
        r.raise_for_status()
        d = r.json()
    if not d.get("found"):
        return f"No GPS position on record for {d.get('user_id', user_id)}."
    dove = d.get("place") or f"{d['lat']:.5f}, {d['lon']:.5f}"
    return (f"Last known position: {dove} ({d['lat']:.5f}, {d['lon']:.5f})\n"
            f"Recorded: {d.get('age_human', '?')} — {d.get('at', '?')}\n"
            f"Accuracy: {d.get('accuracy_m', '?')} m")

@tool("map")
async def where_was_i(start: str = "", end: str = "", user_id: str = DEFAULT_USER) -> str:
    """
    The GPS track between two dates (YYYY-MM-DD), from Dawarich.
    Defaults to the last 30 days. Use for 'where was I on <date>', 'have I been
    to <place> recently', 'where did I go last week'.
    Asking for the shared scope returns only the places where two profiles
    were together.
    """
    params = {"user_id": _live_user(user_id)}
    if start: params["start"] = start
    if end:   params["end"] = end
    async with httpx.AsyncClient(headers=_REST_H, timeout=90) as c:
        r = await c.get(f"{ERI_BRAIN_API_URL}/v1/location/points", params=params)
        if r.status_code in (404, 503):
            return "Location unavailable: no location source (phone or Dawarich connector) is configured for this profile."
        if r.status_code == 502:
            return "Location unavailable: the Dawarich server did not answer."
        r.raise_for_status()
        d = r.json()
    punti = d.get("points") or []
    if not punti:
        if d.get("no_source"):
            return d.get("detail", "No location source configured.")
        return (f"No GPS points between {d.get('start','?')} and {d.get('end','?')}. "
                "The phone only records while tracking is active, so gaps are common.")
    # Il grezzo sono migliaia di coppie lat/lon: illeggibili per un modello e
    # inutili come risposta. Si restituiscono gli estremi e il conteggio, e si
    # rimanda a where_am_i per il dettaglio del posto.
    lat0, lon0 = punti[0][0], punti[0][1]
    latN, lonN = punti[-1][0], punti[-1][1]
    return (f"{len(punti)} GPS points between {d.get('start','?')} and {d.get('end','?')}.\n"
            f"First: {lat0:.5f}, {lon0:.5f}\n"
            f"Last: {latN:.5f}, {lonN:.5f}\n"
            "Note: the phone records only while tracking is active, so the track "
            "is sparse and absence of points does not mean absence of travel.")

# ── RAG document search ────────────────────────────────────────────────────

@tool()
async def search_documents(query: str, source: str = "", user_id: str = DEFAULT_USER, limit: int = 8) -> str:
    """Search the files ingested from Paperless, Nextcloud and AFFiNE: invoices, contracts, letters, mails, manuals, notes. Use it ONLY when the user asks about a document or file. Not for facts about the user's life: those are in search_memories, search it first.

    Do not repeat the same search: if it finds nothing, say so or try search_memories.
    source: optional filter — 'paperless', 'nextcloud', 'affine' (leave empty for all).
    Each hit shows its doc_id: pass it to get_document to read the full text (hits are short previews, and long documents come in pages: follow the TRUNCATED footer).
    """
    async with httpx.AsyncClient(headers=_REST_H, timeout=60) as c:
        r = await c.post(f"{RAG_API}/v1/search",
            json={"query": query, "user_id": effective_user(user_id),
                  "source": source if source else None, "limit": limit})
        r.raise_for_status()
        results = r.json().get("results", [])
        if not results:
            return NO_DOCUMENTS
        lines = []
        for hit in results:
            src   = hit.get("source","?")
            title = hit.get("title","?")
            score = hit.get("score", 0)
            full  = hit.get("text","")
            text  = full[:300]
            if len(full) > 300:
                text += " [preview — call get_document(doc_id) for the full text]"
            doc   = hit.get("doc_id","")
            lines.append(f"[{src}] {title} (score: {score:.2f}, doc_id: {doc})\n{text}")
        return "\n\n---\n\n".join(lines)

DOC_PAGE_DEFAULT = 20000
DOC_PAGE_MAX = 60000


def paginate_document_text(title: str, source: str, text: str, offset: int = 0,
                           max_chars: int = DOC_PAGE_DEFAULT, doc_id: str = "") -> str:
    """One honest page of a document: the header always carries the total
    length, and a document that continues ends with a footer saying exactly
    how to get the rest (never a silent cut)."""
    total = len(text)
    try:
        max_chars = int(max_chars)
    except (TypeError, ValueError):
        max_chars = DOC_PAGE_DEFAULT
    max_chars = DOC_PAGE_DEFAULT if max_chars <= 0 else min(max_chars, DOC_PAGE_MAX)
    try:
        offset = max(0, int(offset))
    except (TypeError, ValueError):
        offset = 0
    head = f"# {title} [{source}]\n[document length: {total} chars]\n\n"
    if offset >= total and total:
        return head + f"[END: offset {offset} is past the end of the document ({total} chars)]"
    end = min(total, offset + max_chars)
    out = head + text[offset:end]
    if end < total:
        out += (f"\n\n[TRUNCATED: showing chars {offset}-{end} of {total}. "
                f"Call get_document(doc_id=\"{doc_id}\", offset={end}) to continue]")
    elif offset > 0:
        out += f"\n\n[END OF DOCUMENT: chars {offset}-{end} of {total}]"
    return out


@tool()
async def get_document(doc_id: str, user_id: str = DEFAULT_USER, offset: int = 0,
                       max_chars: int = DOC_PAGE_DEFAULT) -> str:
    """Read the text of one indexed document by its doc_id (from search_documents or
    list_documents), one page at a time. The header gives the total length. If the
    answer ends with «[TRUNCATED: ...]» the document is NOT complete: call
    get_document again with the offset it names, and keep going until there is no
    TRUNCATED footer, before answering about the whole document (contracts, terms,
    long manuals are often longer than one page).
    offset: first character to return (default 0). max_chars: page size (default
    20000, at most 60000)."""
    async with httpx.AsyncClient(headers=_REST_H, timeout=30) as c:
        r = await c.get(f"{RAG_API}/v1/document",
                        params={"doc_id": doc_id, "user_id": effective_user(user_id)})
        if r.status_code == 404:
            return f"Document '{doc_id}' not found."
        r.raise_for_status()
        doc = r.json()
        text = "\n".join(ch.get("text","") for ch in doc.get("chunks", []))
        return paginate_document_text(doc.get("title","?"), doc.get("source","?"), text,
                                      offset, max_chars, doc_id)

_DATE_NOTE = ("Dates are indexing dates (when the document entered the Brain), "
              "not the document's own date.")
_DOC_DATE_NOTE = "Dates are the documents' own dates (from their source)."


async def _documents_query(body: dict) -> dict:
    async with httpx.AsyncClient(headers=_REST_H, timeout=30) as c:
        r = await c.post(f"{RAG_API}/v1/documents/query", json=body)
        if r.status_code == 422:
            raise ValueError(f"invalid filter: {r.text[:300]}")
        if r.status_code == 504:
            raise ValueError("the query was too slow: add a filter (source, title_contains, dates)")
        r.raise_for_status()
        return r.json()


def _doc_filters(source: str, category: str, tag: str, title_contains: str,
                 indexed_from: str, indexed_to: str, date_from: str = "",
                 date_to: str = "", correspondent: str = "", document_type: str = "") -> dict:
    body: dict = {}
    if source:
        body["source"] = source
    if category:
        body["category"] = category
    if tag:
        body["tags_any"] = [tag]
    if title_contains:
        body["title_contains"] = title_contains
    if correspondent:
        body["correspondent"] = correspondent
    if document_type:
        body["document_type"] = document_type
    if indexed_from:
        body["indexed_from"] = indexed_from
    if indexed_to:
        body["indexed_to"] = indexed_to
    if date_from:
        body["date_from"] = date_from
    if date_to:
        body["date_to"] = date_to
    return body


def _doc_notes_mcp(d: dict) -> list:
    """Same note text as brain-assist's _doc_notes (SPEC §119): one line per
    date basis, plus how many matching documents had no date to judge."""
    basis = d.get("date_basis")
    if basis == "doc_date":
        notes = [_DOC_DATE_NOTE]
        undated = int(d.get("undated_excluded") or 0)
        if undated:
            notes.append(f"{undated} matching documents have no date and are not counted.")
        return notes
    if basis == "indexed_at":
        return [_DATE_NOTE]
    return []


@tool()
async def list_documents(user_id: str = DEFAULT_USER, source: str = "", limit: int = 50,
                         order: str = "recent", title_contains: str = "",
                         indexed_from: str = "", indexed_to: str = "", date_from: str = "",
                         date_to: str = "", correspondent: str = "",
                         document_type: str = "") -> str:
    """List indexed documents, newest first (order='recent'), by title
    (order='title') or by the document's own date (order='date'), at most
    `limit` (1-50). Filters: source ('paperless', 'nextcloud', …),
    title_contains, correspondent, document_type. Two date ranges, both
    YYYY-MM-DD with `to` exclusive: indexed_from/indexed_to is when the
    document ENTERED the Brain; date_from/date_to is the document's OWN date
    (invoice date, file's modification date, event/photo day) — use that one
    for «invoices of 2025». Shows the total that match: use it, not
    search_documents, for «the latest N documents» or «all documents from
    X». limit=0 returns the legacy full listing grouped by source (can be
    very long)."""
    if limit and limit > 0:
        try:
            d = await _documents_query({
                "user_id": effective_user(user_id), "mode": "list",
                "limit": max(1, min(int(limit), 50)),
                "order": order if order in ("recent", "title", "date") else "recent",
                **_doc_filters(source, "", "", title_contains, indexed_from, indexed_to,
                               date_from, date_to, correspondent, document_type)})
        except ValueError as e:
            return str(e)
        docs = d.get("documents") or []
        if not docs:
            return "No documents match."
        lines = [f"{d.get('total', len(docs))} documents match (showing {len(docs)}).", ""]
        for x in docs:
            doc_date = x.get("doc_date")
            when = f"dated {doc_date}" if doc_date else f"indexed {(x.get('indexed_at') or '')[:10]}"
            meta = x.get("meta") if isinstance(x.get("meta"), dict) else {}
            extra = []
            if meta.get("correspondent"):
                extra.append(f"correspondent: {meta['correspondent']}")
            if meta.get("document_type"):
                extra.append(f"type: {meta['document_type']}")
            extra_s = (", " + ", ".join(extra)) if extra else ""
            lines.append(f"- [{x.get('source', '?')}] {x.get('title') or '?'} "
                         f"({when}{extra_s}, doc_id: {x.get('doc_id', '')})")
        notes = _doc_notes_mcp(d)
        if notes:
            lines += [""] + notes
        return "\n".join(lines)
    async with httpx.AsyncClient(headers=_REST_H, timeout=30) as c:
        params = {"user_id": effective_user(user_id)}
        if source:
            params["source"] = source
        r = await c.get(f"{RAG_API}/v1/sources", params=params)
        r.raise_for_status()
        sources = r.json().get("sources", [])
        if not sources:
            return "No documents indexed yet."
        by_source: dict = {}
        for s in sources:
            src = s.get("source","?")
            by_source.setdefault(src, []).append(f"  - {s.get('title','?')} ({s.get('chunks',0)} chunks)")
        lines = []
        for src, docs in sorted(by_source.items()):
            lines.append(f"{src.upper()} ({len(docs)} docs):\n" + "\n".join(docs))
        return "\n\n".join(lines)


@tool()
async def count_documents(user_id: str = DEFAULT_USER, source: str = "", category: str = "",
                          tag: str = "", title_contains: str = "", indexed_from: str = "",
                          indexed_to: str = "", date_from: str = "", date_to: str = "",
                          correspondent: str = "", document_type: str = "",
                          group_by: str = "") -> str:
    """Count indexed DOCUMENTS exactly (from the index, not from search hits).
    Use it for «how many documents / invoices / files …»: search_documents
    finds the most relevant chunks and cannot count. Filters: source, category,
    tag, title_contains, correspondent, document_type. Two date ranges, both
    YYYY-MM-DD with `to` exclusive: indexed_from/indexed_to is when the
    document ENTERED the Brain; date_from/date_to is the document's OWN date
    (invoice date, file's modification date, event/photo day) — use that one
    for «invoices of 2025». group_by: '' (just the total), 'source',
    'category', 'file_type', 'tag', 'month', 'doc_month', 'doc_year',
    'correspondent' or 'document_type'."""
    body = {"user_id": effective_user(user_id), "mode": "count",
            **_doc_filters(source, category, tag, title_contains, indexed_from, indexed_to,
                           date_from, date_to, correspondent, document_type)}
    if group_by:
        body["group_by"] = group_by
    try:
        d = await _documents_query(body)
    except ValueError as e:
        return str(e)
    lines = [f"{d.get('total', 0)} documents match (exact count from the index)."]
    groups = d.get("groups") or []
    if groups:
        lines.append("")
        lines += [f"- {g.get('key')}: {g.get('count')}" for g in groups]
        if d.get("truncated"):
            lines.append(f"(only the first {len(groups)} groups)")
        if group_by == "tag":
            lines.append("A document with several tags is counted under each of them.")
    notes = _doc_notes_mcp(d)
    if notes:
        lines += [""] + notes
    return "\n".join(lines)

# ── Project registry ──────────────────────────────────────────────────────────

@tool("work")
async def list_projects(status: str = "") -> str:
    """List all projects in the registry with their Forgejo/GitHub URLs.
    Call this before tagging a memory with project= to verify the slug exists.
    status: optional filter — 'active', 'archived' (leave empty for all)."""
    _require_owner()
    params: dict = {}
    if status:
        params["status"] = status
    async with httpx.AsyncClient(headers=_REST_H, timeout=30) as c:
        r = await c.get(f"{ERI_BRAIN_API_URL}/v1/projects/", params=params)
        r.raise_for_status()
        projects = r.json().get("results", [])
    if not projects:
        return "No projects registered yet."
    lines = []
    for p in projects:
        url = p.get("forgejo_url") or p.get("github_url") or ""
        desc = f" — {p['description']}" if p.get("description") else ""
        lang = f" [{p['language']}]" if p.get("language") else ""
        line = f"{p['slug']}: {p['name']}{lang}{desc}"
        if url:
            line += f"\n  → {url}"
        lines.append(line)
    return f"{len(projects)} projects:\n" + "\n".join(lines)


@tool("work")
async def create_project(slug: str, name: str, forgejo_url: str = "",
                          github_url: str = "", description: str = "",
                          language: str = "") -> str:
    """Register a new project in the project registry. Call this when the user
    mentions a project not returned by list_projects. slug must be lowercase
    kebab-case (e.g. 'my-new-app'). forgejo_url / github_url are optional."""
    _require_owner()
    async with httpx.AsyncClient(headers=_REST_H, timeout=30) as c:
        r = await c.post(f"{ERI_BRAIN_API_URL}/v1/projects/",
            json={"slug": slug, "name": name,
                  "forgejo_url": forgejo_url or None,
                  "github_url": github_url or None,
                  "description": description or None,
                  "language": language or None})
        if r.status_code == 409:
            return f"Project '{slug}' already exists."
        r.raise_for_status()
        return f"Project '{slug}' registered."


# ── Personal/family knowledge base (SiYuan) ─────────────────────────────────

@tool("wiki")
async def search_knowledge(query: str, limit: int = 10) -> str:
    """Search the personal/household knowledge base (SiYuan wiki) — brain-dump
    notes, ideas, how-tos. Shared across the deployment, not user-scoped."""
    _require_owner()
    async with httpx.AsyncClient(headers=_REST_H, timeout=30) as c:
        r = await c.post(f"{ERI_BRAIN_API_URL}/v1/knowledge/search", json={"query": query, "limit": limit})
        r.raise_for_status()
        blocks = r.json().get("data", {}).get("blocks", []) or []
        if not blocks:
            return "No matching notes found."
        return "\n\n".join(
            f"[{b.get('id','?')}] {b.get('hPath','')}\n{(b.get('content') or '')[:400]}"
            for b in blocks)

@tool("wiki")
async def save_note(path: str, markdown: str) -> str:
    """Create a new note in the personal knowledge base. path: e.g.
    '/ideas/kitchen-renovation' (folders via slashes)."""
    _require_owner()
    async with httpx.AsyncClient(headers=_REST_H, timeout=30) as c:
        r = await c.post(f"{ERI_BRAIN_API_URL}/v1/knowledge/note", json={"path": path, "markdown": markdown})
        r.raise_for_status()
        return f"Note created: {path} (id: {r.json().get('data')})"

@tool("wiki")
async def append_note(doc_id: str, markdown: str) -> str:
    """Append content to an existing note/document by its SiYuan block id
    (from search_knowledge)."""
    _require_owner()
    async with httpx.AsyncClient(headers=_REST_H, timeout=30) as c:
        r = await c.post(f"{ERI_BRAIN_API_URL}/v1/knowledge/append",
            json={"parent_id": doc_id, "markdown": markdown})
        r.raise_for_status()
        return "Appended."

# ── Tasks: the caller's own task store ──────────────────────────────────────
# Each person's tasks live in THEIR store (CalDAV on their Nextcloud by
# default, or their own Vikunja if they linked one), resolved by brain-assist
# behind eri-brain-api's /v1/tasks/* (SPEC §36.11). The same tasks ERI Task and
# ERI's `task_*` tools see. Ids are the short refs shown as [abc123].

def _task_line(t: dict) -> str:
    bits = [f"[{t.get('id')}] {t.get('title')}"]
    if t.get("due"):
        bits.append(f"due {t['due']}")
    if t.get("list"):
        bits.append(f"list {t['list']}")
    if t.get("priority"):
        bits.append(f"priority {t['priority']}")
    if t.get("done"):
        bits.append("done")
    return " — ".join(bits)


async def _tasks_call(method: str, path: str, *, params: Optional[dict] = None,
                      json_body: Optional[dict] = None):
    """(data, None) or (None, a message for the model) for a known refusal
    (no task store linked, task not found, invalid input)."""
    async with httpx.AsyncClient(headers=_REST_H, timeout=30) as c:
        r = await c.request(method, f"{ERI_BRAIN_API_URL}/v1/tasks{path}", params=params, json=json_body)
    if r.status_code in (404, 409, 412, 422, 501, 503):
        code = r.headers.get("X-Error-Code", "")
        try:
            detail = r.json().get("detail") or ""
        except ValueError:
            detail = ""
        if not isinstance(detail, str):
            detail = ""
        detail = detail[:200]
        if code == "tasks.not_configured":
            return None, ("No task store is linked for this person: link Nextcloud (or a "
                          "Vikunja account) under Settings → Connected modules → Tasks.")
        return None, f"Task error ({code or r.status_code}): {detail}"
    r.raise_for_status()
    return (r.json() if r.status_code != 204 else None), None


def _task_user(requested: str) -> str:
    """Tasks are personal: the caller's OWN store (a `reader` grant on
    somebody opens their memories, not their to-do list); a service token
    (`all`) may name any user. eri-brain-api sees this server's service token, so
    the check has to be here."""
    u = effective_user(requested)
    scopes = token_scopes() or []
    if "all" in scopes:
        return u
    if u != _caller_primary(scopes):
        raise PermissionError("tasks are personal: only your own task store")
    return u


def _live_user(requested: str) -> str:
    """Live personal services (GPS, CRM): the caller's own person, their groups and agents, or a service
    token. A `reader` grant on somebody opens their memories, never their live position or contacts: eri-brain-api
    sees this server's service token, so the check has to be here (audit 2026-12, V5-C1)."""
    u = effective_user(requested)
    scopes = token_scopes() or []
    if "all" in scopes:
        return u
    if u not in (token_writable() or []):
        raise PermissionError("live personal services (location, contacts) are only your own")
    return u


@tool("tasks")
async def list_task_projects(user_id: str = "") -> str:
    """List the person's task lists (their own task store). Each list's id can
    be passed to list_tasks / create_task."""
    data, err = await _tasks_call("GET", "/lists", params={"user_id": _task_user(user_id)})
    if err:
        return err
    lists = data.get("lists") or []
    if not data.get("configured"):
        return "No task store is linked for this person."
    if not lists:
        return "No task lists yet."
    default = data.get("default_list_id")
    return "\n".join(f"[{tl['id']}] {tl['name']}" + (" (default)" if tl["id"] == default else "")
                     + (" (read-only)" if tl.get("readonly") else "") for tl in lists)


@tool("tasks")
async def list_tasks(list_id: str = "", done: bool = False, user_id: str = "") -> str:
    """List the person's tasks, optionally only one list (id from
    list_task_projects). done=False (default) shows only open tasks."""
    params = {"user_id": _task_user(user_id), "done": "true" if done else "false"}
    if list_id:
        params["list_id"] = list_id
    data, err = await _tasks_call("GET", "/", params=params)
    if err:
        return err
    if not data.get("configured"):
        return "No task store is linked for this person."
    tasks = data.get("tasks") or []
    if not tasks:
        return "No tasks found."
    return "\n".join(_task_line(t) for t in tasks)


@tool("tasks")
async def create_task(title: str, list_id: str = "", notes: str = "", due: str = "",
                      priority: int = 0, user_id: str = "") -> str:
    """Create a task in the person's own task store. list_id: from
    list_task_projects (empty = their default list). due: 'YYYY-MM-DD' for a
    day, or ISO datetime with offset e.g. '2026-07-15T09:00:00+02:00'.
    priority: 0 none, 1 low, 2 medium, 3 high."""
    body: dict = {"title": title, "user_id": _task_user(user_id), "priority": priority}
    if list_id:
        body["list_id"] = list_id
    if notes:
        body["notes"] = notes
    if due:
        body["due"] = due
    data, err = await _tasks_call("POST", "/", json_body=body)
    if err:
        return err
    return f"Task created: {_task_line(data)}"


@tool("tasks")
async def update_task(task_id: str, title: str = "", done: Optional[bool] = None,
                      due: str = "", notes: str = "", priority: int = -1,
                      clear_due: bool = False, list_id: str = "", user_id: str = "") -> str:
    """Update a task by its id (the [abc123] ref from list_tasks) — only pass
    fields that change. done=True completes it (a recurring task moves to its
    next occurrence); clear_due=True removes the due date; list_id moves it."""
    body: dict = {"user_id": _task_user(user_id)}
    if title:
        body["title"] = title
    if done is not None:
        body["done"] = done
    if clear_due:
        body["due"] = None
    elif due:
        body["due"] = due
    if notes:
        body["notes"] = notes
    if priority >= 0:
        body["priority"] = priority
    if list_id:
        body["list_id"] = list_id
    data, err = await _tasks_call("PATCH", f"/{safe_id(task_id.strip().strip('[]'), 'task id')}", json_body=body)
    if err:
        return err
    return f"Task updated: {_task_line(data)}"

# ── People / CRM (Monica) ────────────────────────────────────────────────────

@tool("crm")
async def list_contacts(query: str = "", limit: int = 20, user_id: str = "") -> str:
    """List/search people in the personal CRM (Monica). Pass query to filter by
    name. Returns each contact's id (use it with the other crm tools)."""
    async with httpx.AsyncClient(headers=_REST_H, timeout=30) as c:
        r = await c.get(f"{ERI_BRAIN_API_URL}/v1/crm/contacts", params={"query": query, "limit": limit,
                                "user_id": _live_user(user_id)})
        r.raise_for_status()
        contacts = r.json().get("contacts", [])
        if not contacts:
            return "No contacts found."
        return "\n".join(f"[{x['id']}] {x['name']}" + (f" — {x['description']}" if x.get('description') else "")
                         for x in contacts)

@tool("crm")
async def get_contact(contact_id: int, user_id: str = "") -> str:
    """Full detail for one CRM contact (fields, addresses, description)."""
    async with httpx.AsyncClient(headers=_REST_H, timeout=30) as c:
        r = await c.get(f"{ERI_BRAIN_API_URL}/v1/crm/contacts/{int(contact_id)}",
                        params={"user_id": _live_user(user_id)})
        r.raise_for_status()
        d = r.json()
        d = d.get("contact") or d   # eri-brain-api wraps the Monica record
        return json.dumps({"id": d.get("id"), "name": d.get("complete_name"),
                           "description": d.get("description"),
                           "information": d.get("information")}, ensure_ascii=False)[:1500]

@tool("crm")
async def log_interaction(contact_id: int, summary: str, description: str = "",
                          happened_at: str = "", user_id: str = "") -> str:
    """Log an interaction/activity with a person (e.g. 'called mum', 'lunch with
    Marco'). happened_at: YYYY-MM-DD (default today)."""
    async with httpx.AsyncClient(headers=_REST_H, timeout=30) as c:
        r = await c.post(f"{ERI_BRAIN_API_URL}/v1/crm/activities",
            json={"contact_id": contact_id, "summary": summary,
                  "description": description, "happened_at": happened_at or None,
                  "user_id": effective_writer(user_id)})
        r.raise_for_status()
        return f"Interaction logged for contact {contact_id}."

@tool("crm")
async def add_contact_note(contact_id: int, body: str, user_id: str = "") -> str:
    """Attach a free-text note to a CRM contact."""
    async with httpx.AsyncClient(headers=_REST_H, timeout=30) as c:
        r = await c.post(f"{ERI_BRAIN_API_URL}/v1/crm/notes",
            json={"contact_id": contact_id, "body": body,
                  "user_id": effective_writer(user_id)})
        r.raise_for_status()
        return f"Note added to contact {contact_id}."

@tool("crm")
async def create_reminder(contact_id: int, title: str, initial_date: str,
                          frequency_type: str = "one_time", frequency_number: int = 1,
                          user_id: str = "") -> str:
    """Create a reminder about a person (e.g. birthday, follow-up).
    initial_date: YYYY-MM-DD. frequency_type: one_time | week | month | year."""
    async with httpx.AsyncClient(headers=_REST_H, timeout=30) as c:
        r = await c.post(f"{ERI_BRAIN_API_URL}/v1/crm/reminders",
            json={"contact_id": contact_id, "title": title,
                  "initial_date": initial_date,
                  "frequency_type": frequency_type, "frequency_number": frequency_number,
                  "user_id": effective_writer(user_id)})
        r.raise_for_status()
        return f"Reminder created for contact {contact_id}."


if __name__ == "__main__":
    # Standalone: one listener, the process-wide AUTH_MODE. The image runs `python -m eri_mcp` instead.
    __getattr__("mcp").run(transport="streamable-http", host="0.0.0.0", port=8766)
