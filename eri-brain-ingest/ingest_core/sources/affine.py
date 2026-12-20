# SPDX-License-Identifier: MPL-2.0
"""AFFiNE source (through its MCP endpoint)."""

import json
import logging
import re

import httpx

from ingest_core import config
from ingest_core.config import AFFINE_MCP_URL, MIN_DOC_CHARS
from ingest_core.distill import enqueue_weekly_distill
from ingest_core.files import delete_markdown, md_exists, write_markdown
from ingest_core.rag import (
    evict_if_owner_changed,
    is_known_unchanged,
    rag_delete_known_owners,
    rag_fetch_known,
    rag_ingest,
)
from ingest_core.scopes import user_for_affine
from ingest_core.state import load_state, save_state
from ingest_core.text import _md5, is_configured
from ingest_core import outcome

log = logging.getLogger("ingest")

def _affine_mcp_url(ws_id: str) -> str:
    """Per-workspace MCP endpoint, derived from the configured URL pattern."""
    # Derived from AFFINE_URL: the host used to be hard-wired, and with an empty
    # AFFINE_WORKSPACE_ID (the normal case) this branch is not reached anyway.
    base = AFFINE_MCP_URL or (f"{config.AFFINE_URL.rstrip('/')}/api/workspaces/{config.AFFINE_WS or '_'}/mcp"
                              if config.AFFINE_URL else "")
    return re.sub(r'/workspaces/[^/]+/mcp', f'/workspaces/{ws_id}/mcp', base)

async def _discover_workspaces() -> tuple:
    """(workspace ids, discovered). `discovered` is False when the list is only
    the configured fallback because discovery failed or came back empty: the
    other workspaces may still exist, so nothing may be pruned from it."""
    try:
        async with httpx.AsyncClient(timeout=30, base_url=config.AFFINE_URL) as c:
            r = await c.post("/graphql",
                headers={"Authorization": f"Bearer {config.AFFINE_TOKEN}",
                         "Content-Type": "application/json"},
                json={"query": "query { workspaces { id } }"})
            body = r.json() or {}
            if body.get("errors"):
                # GraphQL reports a refused token as 200 + `errors` + `data: null` (it used to surface as
                # "'NoneType' object has no attribute 'get'")
                raise RuntimeError(f"AFFiNE GraphQL: {body['errors'][0].get('message', 'unknown error')}")
            ws = [w["id"] for w in ((body.get("data") or {}).get("workspaces") or []) if w.get("id")]
            if ws:
                return ws, True
    except Exception as e:
        log.warning(f"AFFiNE workspace discovery failed ({e}), falling back to configured ws")
    return ([config.AFFINE_WS] if config.AFFINE_WS else []), False

async def affine_list_workspaces() -> list:
    """All workspace ids the token can access — new workspaces are picked up
    automatically, no config change needed."""
    return (await _discover_workspaces())[0]

async def affine_mcp_call(method: str, params: dict, ws_id: str = "") -> dict:
    url = _affine_mcp_url(ws_id or config.AFFINE_WS)
    headers = {
        "Authorization": f"Bearer {config.AFFINE_TOKEN}",
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
    }
    async with httpx.AsyncClient(timeout=30) as c:
        r = await c.post(url, headers=headers,
            json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params})
        # Two formats, both legitimate for an MCP server that declares
        # `Accept: application/json, text/event-stream`: it may answer in SSE
        # (`data: {...}` lines) or in plain JSON, and it is the server that chooses.
        #
        # Only the SSE branch used to exist. AFFiNE answers in plain JSON, so no
        # `data: ` line was ever found and every document died on
        # "No data in MCP response" — downgraded to a warning by the per-document
        # try/except, while the connector finished normally and declared itself
        # `complete`. Result: zero AFFiNE documents in the archive, ever, with
        # nothing looking broken. Verified on 2026-08-01: the same call made by
        # hand returned the content without problems.
        for line in r.text.splitlines():
            if line.startswith("data: "):
                return json.loads(line[6:])
        try:
            body = r.json()
        except ValueError:
            raise Exception(f"MCP: risposta non interpretabile (HTTP {r.status_code}, "
                            f"{len(r.text)} byte)")
        if isinstance(body, dict) and ("result" in body or "error" in body):
            return body
        raise Exception(f"MCP: risposta senza result ne' error (HTTP {r.status_code})")

async def ingest_affine():
    # The workspace id is optional (the catalog and the docs say so): the workspaces are discovered.
    if not is_configured(config.AFFINE_TOKEN, config.AFFINE_URL):
        log.info("AFFiNE: non configurato, skip"); return
    known = await rag_fetch_known("affine")
    state = load_state()
    live_ids: set = set()
    n = 0
    try:
        gql_headers = {"Authorization": f"Bearer {config.AFFINE_TOKEN}",
                       "Content-Type": "application/json"}
        workspaces, discovered = await _discover_workspaces()
        log.info(f"AFFiNE: {len(workspaces)} workspace(s)")
        docs = []
        async with httpx.AsyncClient(timeout=30, base_url=config.AFFINE_URL) as c:
            for ws_id in workspaces:
                offset, ws_count = 0, 0
                while True:
                    r = await c.post("/graphql", headers=gql_headers, json={
                        "query": """query($wsId: String!, $p: PaginationInput!) {
                          workspace(id: $wsId) { docs(pagination: $p) {
                            edges { node { id title updatedAt } }
                          }}
                        }""",
                        "variables": {"wsId": ws_id, "p": {"first": 100, "offset": offset}}
                    })
                    r.raise_for_status()
                    body = r.json()
                    if body.get("errors"):
                        msg = body['errors'][0].get('message', 'unknown error')
                        hint = (" (the AFFiNE token was refused: renew AFFINE_TOKEN / the connection's token)"
                                if "sign in" in msg.lower() else "")
                        raise RuntimeError(f"AFFiNE GraphQL: {msg}{hint}")
                    edges = body.get("data",{}).get("workspace",{}).get("docs",{}).get("edges",[])
                    ws_docs = [{**e["node"], "ws_id": ws_id} for e in edges if e.get("node")]
                    docs.extend(ws_docs); ws_count += len(ws_docs)
                    if len(ws_docs) < 100:
                        break
                    offset += len(ws_docs)
                log.info(f"AFFiNE ws {ws_id[:8]}: {ws_count} documenti")

        for doc in docs:
            raw_doc_id = doc.get("id")
            doc_id = f"affine:{raw_doc_id}" if raw_doc_id else ""
            if not doc_id:
                continue
            title  = doc.get("title") or raw_doc_id[:8]
            live_ids.add(doc_id)
            owner = user_for_affine(doc.get("ws_id", ""))
            # updatedAt unchanged since last cycle → skip the MCP read entirely
            updated = str(doc.get("updatedAt") or "")
            prev = state.get(f"affine:{raw_doc_id}", {})
            if updated and prev.get("updatedAt") == updated:
                same_owner = owner in known.get(doc_id, {})
                if prev.get("status") == "empty" or (same_owner and md_exists("affine", title, doc_id, owner)):
                    continue
            try:
                result = await affine_mcp_call("tools/call", {
                    "name": "read_document", "arguments": {"docId": raw_doc_id}
                }, ws_id=doc.get("ws_id", ""))
                content = ""
                mc = result.get("result", {})
                if isinstance(mc, dict) and mc.get("isError"):
                    # An MCP error arrives in the same shape as a success:
                    # `content: [{type: text, text: "..."}]`. Without this check
                    # "Doc with id X not found." (43 characters, above the 20-char threshold)
                    # would be indexed as the document's CONTENT — i.e. an error message
                    # ending up in the embeddings and coming back in searches as if it were
                    # a note.
                    testo = " ".join(i.get("text", "") for i in mc.get("content", [])
                                     if isinstance(i, dict))
                    raise Exception(f"MCP isError: {testo[:120]}")
                if isinstance(mc, dict):
                    for item in mc.get("content", []):
                        if isinstance(item, dict) and item.get("type") == "text":
                            content += item.get("text", "")
                if not content or len(content.strip()) < MIN_DOC_CHARS:
                    state[f"affine:{raw_doc_id}"] = {"updatedAt": updated, "status": "empty"}
                    continue
                h = _md5(content)
                state[f"affine:{raw_doc_id}"] = {"updatedAt": updated, "status": "ok"}
                if is_known_unchanged(known, doc_id, h, owner) and md_exists("affine", title, doc_id, owner):
                    log.debug(f"AFFiNE: '{title}' unchanged, skip")
                    continue
                await evict_if_owner_changed(known, doc_id, owner, "affine")
                write_markdown(content, "affine", title, doc_id, h, user=owner)
                ok = await rag_ingest(content, "affine", title, doc_id,
                                      content_hash=h, user=owner)
                if ok:
                    n += 1
                    log.info(f"AFFiNE RAG: '{title}' → {owner} ({len(content)} chars)")
                    await enqueue_weekly_distill("affine", title, doc_id, h, owner, updated)
            except Exception as e:
                log.warning(f"AFFiNE '{title}': {e}")
        # A transient discovery failure leaves only the configured workspace
        # listed: the documents of every other one would look "stale".
        stale = set(known) - live_ids if discovered else set()
        if not discovered and set(known) - live_ids:
            log.warning("AFFiNE: workspace discovery incomplete, stale-document pruning skipped this cycle")
        for doc_id in stale:
            deleted = await rag_delete_known_owners(doc_id, "affine", known)
            delete_markdown("affine", doc_id)
            state.pop(f"affine:{doc_id.removeprefix('affine:')}", None)
            log.info(f"AFFiNE: deleted stale doc_id={doc_id} ({deleted} chunks)")
        save_state(state)
        log.info(f"AFFiNE: {n} nuovi/aggiornati, {len(stale)} eliminati")
    except Exception as e:
        outcome.failed(f"AFFiNE error: {e}")
