# SPDX-License-Identifier: MPL-2.0
"""Local folder source: a mounted directory of notes and documents (SPEC §784).

The connector (`brain_core/connectors/local_folder.py`) lists and reads; this
module is the pipeline around it, like every other source: change detection,
the Markdown mirror, the RAG queue and the removal of what disappeared. PDF and
DOCX go through the SAME extractors Nextcloud files use (`extract_text`: PDF text
layer, OCR through `ocr-proxy` for scans when one is configured).
"""

import asyncio
import logging

from brain_core.connectors.base import Connection
from brain_core.connectors.local_folder import LocalFolder, LocalFolderError
from ingest_core.config import OCR_METADATA, PDF_PAGES
from ingest_core.distill import enqueue_weekly_distill
from ingest_core.extract import extract_text
from ingest_core.files import _is_excluded_path, delete_markdown, md_exists, write_markdown
from ingest_core.rag import is_known_unchanged, rag_delete_known_owners, rag_fetch_known, rag_ingest
from ingest_core.scopes import connections
from ingest_core.stale import stale_verdict
from ingest_core.state import load_state, save_state
from ingest_core.text import _md5, is_configured
from ingest_core import outcome

log = logging.getLogger("ingest")

SOURCE = "local_folder"


async def ingest_local_folder():
    """One pass per person who pointed ERI at a folder."""
    for owner, cfg in connections(SOURCE):
        if not is_configured(cfg.get("path")):
            log.info(f"LocalFolder[{owner}]: non configurato, skip"); continue
        await outcome.per_account("LocalFolder", owner, _ingest_one(owner, cfg))


async def _ingest_one(owner: str, cfg: dict):
    connector = LocalFolder()
    conn = Connection(service=SOURCE, owner=owner, config=dict(cfg))
    try:
        refs = await connector.list(conn)
    except LocalFolderError as e:
        # Un elenco non riuscito NON è «cartella vuota»: niente cancellazioni.
        outcome.failed(f"LocalFolder[{owner}]: {e}; ciclo saltato, nulla viene rimosso")
        return
    # The operator's INGEST_EXCLUDED_PATHS (the same list Nextcloud honours).
    refs = [r for r in refs if not _is_excluded_path("/" + r.extra.get("rel", ""))]
    known = await rag_fetch_known(SOURCE, only_user=owner)
    state = load_state()
    seen = state.setdefault("_local_folder", {}).setdefault(owner, {})
    live: set = set()
    n = 0
    for ref in refs:
        doc_id = ref.ref_id
        live.add(doc_id)
        title = ref.title
        # mtime+size invariati e documento già indicizzato (o noto vuoto/escluso):
        # non si rilegge nemmeno il file. È ciò che rende il giro quotidiano
        # economico anche con PDF che richiederebbero OCR.
        prev = seen.get(doc_id) or {}
        # `is_known_unchanged` e non `doc_id in known`: il valore noto porta anche la
        # versione della pipeline, e al suo cambio ogni documento va rifatto.
        if prev.get("v") == ref.version and (
                prev.get("st") in ("empty", "excluded")
                or (prev.get("h") and is_known_unchanged(known, doc_id, prev["h"], owner))):
            if prev.get("st") == "excluded":
                live.discard(doc_id)
            continue
        try:
            doc = await connector.fetch(conn, ref)
            ftype = doc.file_type
            text = doc.text
            title = doc.title or title
            if doc.metadata.get("needs_extraction"):
                data = await asyncio.to_thread(connector.read_bytes, conn, ref)
                fname = ref.extra.get("rel", title).rsplit("/", 1)[-1]
                text = await extract_text(data, fname)
        except Exception as e:
            log.warning(f"LocalFolder[{owner}]: '{ref.extra.get('rel', doc_id)}' non leggibile: {e}")
            continue
        if doc.metadata.get("excluded"):
            live.discard(doc_id)
            seen[doc_id] = {"v": ref.version, "st": "excluded"}
            continue
        h = _md5(text)
        if is_known_unchanged(known, doc_id, h, owner) and md_exists(SOURCE, title, doc_id, owner):
            seen[doc_id] = {"v": ref.version, "st": "ok", "h": h}
            continue
        is_pdf = ftype == "pdf"
        write_markdown(text, SOURCE, title, doc_id, h, ftype, user=owner)
        ok = await rag_ingest(text, SOURCE, title, doc_id, ftype, content_hash=h, user=owner,
                              ocr_metadata=OCR_METADATA.get() if is_pdf else None,
                              doc_date=doc.source_date or ref.source_date,
                              pages=PDF_PAGES.get() if is_pdf else None)
        if ok:
            n += 1
            seen[doc_id] = {"v": ref.version, "st": "ok", "h": h}
            log.info(f"LocalFolder RAG: '{title}' → {owner} ({ftype})")
            await enqueue_weekly_distill(SOURCE, title, doc_id, h, owner, doc.source_date or ref.source_date)
        elif len(text.strip()) < 40:
            seen[doc_id] = {"v": ref.version, "st": "empty"}     # niente da indicizzare: non riprovare a ogni giro
    stale = set(known) - live
    allowed, why = stale_verdict(len(known), len(stale))
    if not allowed:
        log.error(f"LocalFolder[{owner}]: NOT deleting {len(stale)} stale documents: {why}")
        stale = set()
    for doc_id in stale:
        deleted = await rag_delete_known_owners(doc_id, SOURCE, known)
        delete_markdown(SOURCE, doc_id, owner)
        seen.pop(doc_id, None)
        log.info(f"LocalFolder: deleted stale '{doc_id}' ({deleted} chunks)")
    for doc_id in set(seen) - live - set(known):
        if seen[doc_id].get("st") != "excluded":
            seen.pop(doc_id, None)
    save_state(state)
    log.info(f"LocalFolder[{owner}]: {n} nuovi/aggiornati, {len(stale)} eliminati")
