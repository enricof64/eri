# SPDX-License-Identifier: MPL-2.0
"""SiYuan and notes sources."""

import logging
from datetime import datetime, timezone

import httpx

from ingest_core import config
from ingest_core.config import _REST_H, ERI_BRAIN_API_URL, SIYUAN_OWNER
from ingest_core.distill import enqueue_weekly_distill
from ingest_core.files import delete_markdown, md_exists, write_markdown
from ingest_core.rag import (
    evict_if_owner_changed,
    is_known_unchanged,
    rag_delete_known_owners,
    rag_fetch_known,
    rag_ingest,
)
from ingest_core.scopes import all_users, connections
from ingest_core.text import _md5, _siyuan_date, is_configured
from ingest_core import outcome

log = logging.getLogger("ingest")

# ── Source ingestors ───────────────────────────────────────────────────────

async def _siyuan_api(c: httpx.AsyncClient, path: str, payload: dict):
    r = await c.post(path, json=payload, headers={"Authorization": f"Token {config.SIYUAN_TOKEN}"})
    r.raise_for_status()
    body = r.json()
    if body.get("code", 0) != 0:
        raise RuntimeError(f"SiYuan {path}: {body.get('msg')}")
    return body.get("data")

async def siyuan_notebook_routes():
    """Configured SiYuan notebook ownership, or None when it cannot be read.

    None and not {}: with an empty map every notebook falls back to
    SIYUAN_OWNER, and a run with a transient eri-brain-api outage would re-label —
    evict and re-index — every notebook mapped to `family` or an agent. The
    caller skips the cycle instead."""
    try:
        async with httpx.AsyncClient(timeout=15, headers=_REST_H) as c:
            r = await c.get(f"{ERI_BRAIN_API_URL}/v1/siyuan/notebooks")
            r.raise_for_status()
        return {
            item["id"]: {"owner": item["owner_id"],
                         "distill_to_memory": bool(item.get("distill_to_memory"))}
            for item in r.json().get("notebooks", [])
            if item.get("id") and item.get("owner_id")
        }
    except Exception as e:
        log.warning(f"SiYuan: mapping notebook→owner non disponibile ({e}); ciclo saltato")
        return None

async def ingest_siyuan():
    """Embed SiYuan wiki notes into RAG so the shared knowledge base is
    semantically searchable (not just live keyword search) and rank-fused into
    ask_brain's document layer. The live /v1/knowledge/* path stays for freshness."""
    if not config.siyuan_ingest_on():
        log.info("SiYuan: INGEST_SIYUAN=off, skip (no purge)"); return
    if not is_configured(config.SIYUAN_URL, config.SIYUAN_TOKEN):
        log.info("SiYuan: non configurato, skip"); return
    routes = await siyuan_notebook_routes()
    if routes is None:
        return
    known = await rag_fetch_known("siyuan")
    live_ids: set = set()
    n = 0
    try:
        async with httpx.AsyncClient(timeout=60, base_url=config.SIYUAN_URL) as c:
            # Paginate every root document. A fixed LIMIT coupled to stale cleanup
            # can delete valid documents beyond the first page.
            docs = []
            page_size, offset = 1000, 0
            while True:
                page = await _siyuan_api(c, "/api/query/sql", {"stmt":
                    "SELECT id, content, hpath, box, updated FROM blocks WHERE type='d' "
                    f"ORDER BY updated DESC LIMIT {page_size} OFFSET {offset}"}) or []
                docs.extend(page)
                if len(page) < page_size:
                    break
                offset += page_size
            completed = True
            for doc in docs:
                route = routes.get(doc.get("box") or "", {})
                owner = route.get("owner") or SIYUAN_OWNER
                distill = bool(route.get("distill_to_memory", False))
                raw_doc_id = doc.get("id", "")
                doc_id = f"siyuan:{raw_doc_id}" if raw_doc_id else ""
                title  = (doc.get("content") or doc.get("hpath") or "untitled").strip()
                if not doc_id:
                    continue
                try:
                    md = await _siyuan_api(c, "/api/export/exportMdContent", {"id": raw_doc_id})
                except Exception as e:
                    # Enumeration succeeded but this document was not read: retain
                    # its previous index rather than misclassifying it as stale.
                    completed = False
                    live_ids.add(doc_id)
                    log.warning(f"SiYuan export failed '{title}': {e}"); continue
                content = ((md or {}).get("content") or "").strip()
                live_ids.add(doc_id)
                if not content or len(content) < 40:
                    continue
                h = _md5(content)
                if is_known_unchanged(known, doc_id, h, owner) and md_exists("siyuan", title, doc_id, owner):
                    continue
                await evict_if_owner_changed(known, doc_id, owner, "siyuan")
                write_markdown(content, "siyuan", title, doc_id, h, user=owner)
                ok = await rag_ingest(content, "siyuan", title, doc_id,
                                      file_type="markdown", content_hash=h, user=owner)
                if ok:
                    n += 1
                    log.info(f"SiYuan RAG: '{title}' → {owner} ({len(content)} chars)")
                    if distill:
                        await enqueue_weekly_distill("siyuan", title, doc_id, h, owner,
                                                     _siyuan_date(doc.get("updated")))
        stale = set(known) - live_ids if completed else set()
        if not completed:
            log.warning("SiYuan: lettura parziale, cancellazioni stale saltate")
        for doc_id in stale:
            deleted = await rag_delete_known_owners(doc_id, "siyuan", known)
            delete_markdown("siyuan", doc_id)
            log.info(f"SiYuan: deleted stale doc_id={doc_id} ({deleted} chunks)")
        log.info(f"SiYuan: {n} nuovi/aggiornati, {len(stale)} eliminati")
    except Exception as e:
        outcome.failed(f"SiYuan error: {e}")

# ── ERI Note's own store (SPEC §243) ─────────────────────────────────────────
# Notes of a person WITHOUT Nextcloud live in eri-brain-api (`/v1/internal/notes`);
# the Nextcloud ones reach the RAG as ordinary files of the Notes folder
# (`ingest_nextcloud`, source `nextcloud`), so each note is indexed once. This
# pulls the internal ones as source `notes`, doc_id `notes:<owner>:<id>`, the way
# SiYuan does: hash skip, stale deletion, Markdown mirror. The feed already
# leaves out the trash, notes migrated away and folders called `nobrain` (the
# internal store has no tags: the folder name is its equivalent of Nextcloud's
# `nobrain` tag), so those drop out of the RAG at the next pass as stale.
# A copy imported from Nextcloud is skipped only while the connector is linked AND
# nobody has edited it here (`edited`): its Nextcloud file is already indexed; once
# it is edited the Nextcloud file is stale and this one is the live text.
NOTES_MIN_CHARS = 40

async def ingest_notes():
    """One pass per person; whoever has no internal notes produces nothing."""
    nc_linked = {u for u, cfg in connections("nextcloud")
                 if is_configured(cfg.get("url"), cfg.get("user"), cfg.get("password"))}
    failed = []
    for owner in all_users():
        try:
            await _ingest_notes_one(owner, owner in nc_linked)
        except Exception as e:
            # one person's failure must not leave the others unindexed; the source
            # is still reported failed at the end
            outcome.failed(f"Notes[{owner}] error: {e}")
            failed.append(owner)
    if failed:
        raise RuntimeError("notes: ingest failed for " + ", ".join(failed))

async def _ingest_notes_one(owner: str, nextcloud_linked: bool):
    async with httpx.AsyncClient(timeout=60, headers=_REST_H) as c:
        r = await c.get(f"{ERI_BRAIN_API_URL}/v1/internal/notes/feed", params={"user_id": owner})
    if r.status_code == 404:
        log.info("Notes: eri-brain-api senza l'archivio note, skip"); return
    r.raise_for_status()                    # an unreadable feed deletes NOTHING
    feed = r.json().get("notes") or []
    known = await rag_fetch_known("notes", only_user=owner)
    live_ids: set = set()
    n = 0
    for note in feed:
        # A note imported from Nextcloud, with Nextcloud still linked, is already indexed from
        # its files: two copies would give duplicates in the answers
        if (nextcloud_linked and str(note.get("source_ref") or "").startswith("nextcloud:")
                and not note.get("edited")):
            continue                        # unchanged since the import; an edited copy IS indexed
        doc_id = f"notes:{owner}:{note['id']}"
        title = (note.get("title") or "untitled").strip()
        content = (note.get("content") or "").strip()
        if len(content) < NOTES_MIN_CHARS:
            continue
        live_ids.add(doc_id)
        h = _md5(f"{title}\0{content}")
        if is_known_unchanged(known, doc_id, h, owner) and md_exists("notes", title, doc_id, owner):
            continue
        when = ""
        if note.get("modified"):
            when = datetime.fromtimestamp(int(note["modified"]), timezone.utc).strftime("%Y-%m-%d")
        write_markdown(content, "notes", title, doc_id, h, user=owner)
        ok = await rag_ingest(content, "notes", title, doc_id, file_type="markdown",
                              content_hash=h, user=owner, doc_date=when)
        if ok:
            n += 1
            log.info(f"Notes RAG: '{title}' → {owner} ({len(content)} chars)")
            await enqueue_weekly_distill("notes", title, doc_id, h, owner, when)
    stale = set(known) - live_ids
    for doc_id in stale:
        deleted = await rag_delete_known_owners(doc_id, "notes", known)
        delete_markdown("notes", doc_id, user=owner)
        log.info(f"Notes: deleted stale doc_id={doc_id} ({deleted} chunks)")
    log.info(f"Notes[{owner}]: {n} nuovi/aggiornati, {len(stale)} eliminati")
