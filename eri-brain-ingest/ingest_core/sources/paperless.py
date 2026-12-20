# SPDX-License-Identifier: MPL-2.0
"""Paperless-ngx source."""

import asyncio
import json
import logging
from datetime import datetime, timedelta
from urllib.parse import urlparse

import httpx

from brain_core.scopes.labels import QUARANTINE
from ingest_core import config
from ingest_core.config import (
    FULL_RESCAN_DAYS,
    PAPERLESS_PDF_MAX_BYTES,
    PAPERLESS_TAG_USERS,
    PDF_PAGE_NUMBERS,
    TLS_VERIFY,
)
from ingest_core.distill import enqueue_weekly_distill
from ingest_core.files import NODISTILL_TAGS, delete_markdown, md_exists, write_markdown
from ingest_core.rag import (
    evict_if_owner_changed,
    is_known_unchanged,
    rag_delete_known_owners,
    rag_fetch_known,
    rag_ingest,
)
from ingest_core.scopes import (
    PAPERLESS_ROUTING_VERSION,
    PAPERLESS_UNMATCHED,
    PAPERLESS_UNOWNED_USER,
    PAPERLESS_USER_MAP,
    paperless_route,
)
from ingest_core.state import load_state, save_state
from ingest_core.text import _md5, is_configured
from ingest_core import outcome

log = logging.getLogger("ingest")

def _paperless_json(r) -> dict:
    """The JSON body of a Paperless answer, or an error that says what to fix.

    Paperless (Django) answers a request whose Host is not in PAPERLESS_ALLOWED_HOSTS with an HTML page
    "Bad Request (400)", on EVERY route, before authentication. Read as JSON it surfaced as
    "Expecting value: line 2 column 1" on the tags and as a bare 400 on the users, and nothing said why
    (2026-12-19: PAPERLESS_URL used the host's LAN address, which Paperless does not list)."""
    ctype = ((getattr(r, "headers", None) or {}).get("content-type") or "").lower()
    if r.status_code == 400 and ("html" in ctype or "<title>Bad Request" in (getattr(r, "text", "") or "")):
        try:
            host = urlparse(str(r.request.url)).hostname or ""
        except Exception:  # noqa: BLE001 - a response without its request (tests, odd clients)
            host = urlparse(config.PAPERLESS_URL).hostname or ""
        raise RuntimeError(f"Paperless HTTP 400 (HTML page): the host '{host}' of PAPERLESS_URL is not accepted "
                           "by Paperless; add it to PAPERLESS_ALLOWED_HOSTS on the Paperless side, or point "
                           "PAPERLESS_URL at a name Paperless already allows")
    if r.status_code in (401, 403):
        raise RuntimeError(f"Paperless HTTP {r.status_code}: the API token was refused (PAPERLESS_TOKEN)")
    r.raise_for_status()
    return r.json()


async def _paperless_usernames(c, headers: dict) -> dict:
    """{paperless user id: username lowercased}, all pages."""
    out, url = {}, "/api/users/?page_size=100"
    while url:
        r = await c.get(url, headers=headers)
        data = _paperless_json(r)
        for u in data.get("results", []):
            if u.get("id") is not None and u.get("username"):
                out[u["id"]] = str(u["username"]).strip().lower()
        nxt = data.get("next") or ""
        # `next` is absolute and may name the public host: keep path+query only.
        url = (urlparse(nxt).path + ("?" + urlparse(nxt).query if urlparse(nxt).query else "")) if nxt else ""
    return out

async def _paperless_names(c, headers: dict, path: str) -> dict:
    """{id: name} for a Paperless lookup table (correspondents, document_types),
    all pages. Same shape as `_paperless_usernames`, reused for `meta` names
    instead of owner routing: `tag_names` already does this one request per
    cycle for tags, this is the same idea for the other two name tables."""
    out, url = {}, f"{path}?page_size=100"
    while url:
        r = await c.get(url, headers=headers)
        data = _paperless_json(r)
        for item in data.get("results", []):
            if item.get("id") is not None and item.get("name"):
                out[item["id"]] = str(item["name"]).strip()
        nxt = data.get("next") or ""
        url = (urlparse(nxt).path + ("?" + urlparse(nxt).query if urlparse(nxt).query else "")) if nxt else ""
    return out

async def _paperless_token_username(c, headers: dict) -> str:
    """The Paperless account the API token belongs to (= the primary user)."""
    r = await c.get("/api/ui_settings/", headers=headers)
    return str(((_paperless_json(r) or {}).get("user") or {}).get("username") or "").strip().lower()

async def paperless_pages(c, headers: dict, raw_doc_id: str, doc: dict, content: str):
    """SPEC §156: [(page, text), …] of a Paperless PDF, or None.

    One page needs no download: every chunk is page 1. Otherwise the PDF
    Paperless serves (the archived version when there is one — the same OCR
    that produced `content`) is read page by page; `rag_ingest` then places
    those pages inside `content` by matching words. Best effort: any failure
    means no page numbers, never a missing document."""
    if not PDF_PAGE_NUMBERS:
        return None
    if doc.get("mime_type") != "application/pdf" and not doc.get("archived_file_name"):
        return None
    if doc.get("page_count") == 1:
        return [(1, content)]
    try:
        buf = bytearray()
        async with c.stream("GET", f"/api/documents/{raw_doc_id}/download/", headers=headers,
                            timeout=120) as r:
            if r.status_code != 200 or "pdf" not in r.headers.get("content-type", ""):
                return None
            async for part in r.aiter_bytes():
                buf.extend(part)
                if len(buf) > PAPERLESS_PDF_MAX_BYTES:
                    log.info(f"Paperless: id {raw_doc_id} oltre {PAPERLESS_PDF_MAX_BYTES >> 20} MB, "
                             "niente numeri di pagina")
                    return None
        from extractors import pdf as pdfx
        texts = await asyncio.to_thread(pdfx.page_texts, bytes(buf))
        return [(i + 1, t) for i, t in enumerate(texts)]
    except Exception as e:
        log.info(f"Paperless: pagine di id {raw_doc_id} non lette ({e})")
        return None

async def ingest_paperless():
    if not is_configured(config.PAPERLESS_URL, config.PAPERLESS_TOKEN):
        log.info("Paperless: non configurato, skip"); return
    # The API version is declared explicitly: without it Paperless serves the latest one and
    # the response shape can change under an upgrade. 3.0 removes v1 and does not support
    # versions below 9, and it would not fail with an error, it would keep indexing badly in
    # silence. 2.20.15 already serves 9 (verified via the x-api-version header), so pinning
    # it changes nothing today and survives the upgrade.
    headers = {"Authorization": f"Token {config.PAPERLESS_TOKEN}",
               "Accept": "application/json; version=9"}
    known = await rag_fetch_known("paperless")
    sync = ((load_state().get("_sync", {}) or {}).get("paperless") or {})
    last_full = sync.get("full_scan_at")
    full_scan = True
    if last_full:
        try:
            full_scan = datetime.now() - datetime.fromisoformat(last_full).replace(tzinfo=None) >= timedelta(days=FULL_RESCAN_DAYS)
        except (TypeError, ValueError):
            pass
    # A change in the routing rules (code or env) forces one full scan: owner
    # and tags of an unmodified document are not re-read by an incremental run,
    # so it would keep its old owner until the weekly reconciliation.
    routing_sig = _md5(json.dumps([PAPERLESS_ROUTING_VERSION, PAPERLESS_TAG_USERS,
                                   sorted(PAPERLESS_USER_MAP.items()),
                                   PAPERLESS_UNOWNED_USER, PAPERLESS_UNMATCHED]))
    if sync.get("routing") != routing_sig:
        full_scan = True
    modified_after = sync.get("cursor") if not full_scan else None
    max_modified = modified_after or ""
    state = load_state()
    live_ids: set = set()
    n = 0
    try:
        async with httpx.AsyncClient(timeout=30, base_url=config.PAPERLESS_URL, verify=TLS_VERIFY) as c:
            # Tag names decide the OWNER (`paperless_route`), like the user table below: without them every
            # tagged document would be routed as untagged and moved to another person. Same rule as the users:
            # skip the cycle, never route blind. All pages are read (it used to stop at the first 100).
            try:
                tag_names = await _paperless_names(c, headers, "/api/tags/")
            except Exception as e:
                outcome.failed(f"Paperless: tags not readable ({e}); cycle skipped")
                return
            # correspondent/document_type NAMES for `meta` (SPEC §119): a
            # failure here must never block the ingest — the document still
            # gets indexed, just without those two fields, same discipline as
            # the owner-routing fetch above (but that one DOES block, because
            # routing without it would silently mis-file every document).
            correspondent_names: dict = {}
            document_type_names: dict = {}
            try:
                correspondent_names = await _paperless_names(c, headers, "/api/correspondents/")
                document_type_names = await _paperless_names(c, headers, "/api/document_types/")
            except Exception as e:
                log.warning(f"Paperless correspondent/document_type fetch failed: {e}")
            # Owner routing needs the id → username table and the token's own
            # account. Without them an owned document cannot be routed, and
            # routing it anyway would quarantine (= un-index) the whole archive
            # on a transient error: skip the cycle instead.
            try:
                pl_users = await _paperless_usernames(c, headers)
                token_username = await _paperless_token_username(c, headers)
            except Exception as e:
                outcome.failed(f"Paperless: utenti non leggibili ({e}); ciclo saltato")
                return
            quarantined = 0
            completed = True
            page = 1
            while True:
                params = {"page": page, "page_size": 20}
                if modified_after:
                    params["modified__gte"] = modified_after
                r = await c.get("/api/documents/", params=params, headers=headers)
                if r.status_code != 200:
                    completed = False
                    outcome.failed(f"Paperless documents page {page}: HTTP {r.status_code}; scan incomplete")
                    break
                data = r.json()
                for doc in data.get("results", []):
                    content = doc.get("content", "").strip()
                    title   = doc.get("title", "untitled")
                    raw_doc_id = str(doc.get("id", ""))
                    # IDs from Paperless are numeric and overlap with IDs from
                    # other upstreams (notably Monica). Keep the source in the
                    # external ID so a document cannot replace another source.
                    doc_id = f"paperless:{raw_doc_id}" if raw_doc_id else ""
                    if not content or not doc_id:
                        continue
                    live_ids.add(doc_id)
                    owner, why = paperless_route(
                        [tag_names.get(t, "") for t in doc.get("tags", [])],
                        pl_users.get(doc.get("owner")) or "", token_username)
                    if owner == QUARANTINE:
                        # Never silently someone else: an owner we cannot map is
                        # held back, and any copy indexed under a previous rule
                        # (with its distilled facts) is removed.
                        quarantined += 1
                        await evict_if_owner_changed(known, doc_id, QUARANTINE, "paperless")
                        log.warning(f"Paperless: '{title}' (id {raw_doc_id}) in quarantena — "
                                    f"proprietario Paperless non mappato ({why}); "
                                    "vedi PAPERLESS_USER_MAP")
                        continue
                    h = _md5(content)
                    source_version = str(doc.get("modified") or "")
                    max_modified = max(max_modified, source_version)
                    state[f"paperless:{raw_doc_id}"] = {"source_version": source_version, "content_hash": h}
                    if is_known_unchanged(known, doc_id, h, owner) and md_exists("paperless", title, doc_id, owner):
                        log.debug(f"Paperless: '{title}' unchanged, skip")
                        continue
                    await evict_if_owner_changed(known, doc_id, owner, "paperless")
                    write_markdown(content, "paperless", title, doc_id, h, user=owner)
                    doc_meta = {}
                    corr = correspondent_names.get(doc.get("correspondent"))
                    dtype = document_type_names.get(doc.get("document_type"))
                    if corr: doc_meta["correspondent"] = corr
                    if dtype: doc_meta["document_type"] = dtype
                    ok = await rag_ingest(content, "paperless", title, doc_id,
                                          content_hash=h, user=owner,
                                          doc_date=doc.get("created") or doc.get("created_date") or "",
                                          meta=doc_meta,
                                          pages=await paperless_pages(c, headers, raw_doc_id, doc, content))
                    if ok:
                        n += 1
                        log.info(f"Paperless RAG: '{title}' → {owner} ({len(content)} chars)")
                        if any(tag_names.get(t_, "").strip().lower() in NODISTILL_TAGS for t_ in doc.get("tags", [])):
                            log.info(f"Paperless: '{title}' is tagged nodistill, indexed but not distilled")
                        else:
                            await enqueue_weekly_distill("paperless", title, doc_id, h, owner, str(doc.get("created") or doc.get("added") or ""))
                if not data.get("next"): break
                page += 1
        stale = set(known) - live_ids if completed and full_scan else set()
        if not completed:
            log.warning("Paperless: scan incompleta, cancellazioni stale saltate")
        elif not full_scan:
            log.info("Paperless: scansione incrementale, cancellazioni rinviate alla riconciliazione completa")
        for doc_id in stale:
            deleted = await rag_delete_known_owners(doc_id, "paperless", known)
            delete_markdown("paperless", doc_id)
            log.info(f"Paperless: deleted stale doc_id={doc_id} ({deleted} chunks)")
        if completed:
            item = state.setdefault("_sync", {}).setdefault("paperless", {})
            item["last_success_at"] = datetime.now().isoformat()
            if max_modified: item["cursor"] = max_modified
            if full_scan:
                item["full_scan_at"] = item["last_success_at"]
                item["routing"] = routing_sig
                item["quarantined"] = quarantined
            save_state(state)
        log.info(f"Paperless: {n} nuovi/aggiornati, {len(stale)} eliminati, {quarantined} in quarantena "
                 f"({'full' if full_scan else 'incrementale'})")
    except Exception as e:
        outcome.failed(f"Paperless error: {e}")
