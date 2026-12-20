# SPDX-License-Identifier: MPL-2.0
"""Generic WebDAV source (SPEC §784, block B): the files of any WebDAV server, through `brain_core.files`.

A separate source from `nextcloud`, on purpose: the `nextcloud` source keeps its own code and its own document ids (the
WebDAV href, hundreds of thousands of chunks) and is never touched; this one produces `source = "webdav"`. The id of a
document is the server's href exactly as it wrote it, like Nextcloud's, so a project folder can still select a subtree
by prefix.

What is different from Nextcloud: no system tags (a provider without them has none): a folder is kept out of the index
by a `.nobrain` file inside it, which prunes the whole subtree; one pass per account; no per-folder owner rules (the
account is the person). The URL is vetted by `connections()` (outbound guard) before it gets here.
"""

import hashlib
import logging
import os
import tempfile

from brain_core.files import StoreError, WebDavStore
from ingest_core.config import OCR_METADATA, PDF_PAGES, TLS_VERIFY
from ingest_core.distill import enqueue_weekly_distill
from ingest_core.extract import extract_text
from ingest_core.files import (_file_ext, _is_excluded_path, _is_media, _is_supported, _is_too_big, delete_markdown,
                               md_exists, write_markdown)
from ingest_core.media import extract_media_file
from ingest_core.rag import (evict_if_owner_changed, is_known_unchanged, rag_delete_known_owners, rag_fetch_known,
                             rag_ingest)
from ingest_core.scopes import connections
from ingest_core.state import load_state, save_state
from ingest_core.text import _http_date_to_iso, _md5, is_configured

log = logging.getLogger("ingest")

SOURCE = "webdav"
MARKER = ".nobrain"


def _same_server(webdav_url: str, nextcloud_url: str) -> bool:
    """The same server linked twice would index every file twice, under two sources."""
    a, b = (webdav_url or "").strip().rstrip("/").lower(), (nextcloud_url or "").strip().rstrip("/").lower()
    return bool(a and b) and (a == b or a.startswith(b + "/"))


STORE_CLIENT = None          # tests: a callable returning the httpx client the store must use (None = its own)


def _store_for(cfg: dict) -> WebDavStore:
    flavor = str(cfg.get("flavor") or "generic").strip().lower()
    return WebDavStore(cfg["url"], cfg["user"], cfg["password"], "", flavor=flavor if flavor in ("generic", "nextcloud", "owncloud") else "generic",
                       tls_verify=TLS_VERIFY, guard_kind=None, label="WebDAV", client=STORE_CLIENT)


async def ingest_webdav():
    """One pass per linked WebDAV account."""
    nc_urls = {u: str(c.get("url") or "") for u, c in connections("nextcloud")}
    for owner, cfg in connections(SOURCE):
        if not is_configured(cfg.get("url"), cfg.get("user"), cfg.get("password")):
            log.info(f"WebDAV[{owner}]: non configurato, skip"); continue
        if any(_same_server(cfg["url"], u) for u in nc_urls.values()):
            log.error(f"WebDAV[{owner}]: this server is already linked as Nextcloud: it would be indexed twice, skipped")
            continue
        try:
            await _ingest_one(owner, cfg)
        except Exception as e:
            log.error(f"WebDAV[{owner}] error: {type(e).__name__}: {e}")


async def _ingest_one(owner: str, cfg: dict):
    store = _store_for(cfg)
    base = "/" + (cfg.get("path") or "/").strip("/")
    max_dirs = int(os.getenv("WEBDAV_MAX_DIRS") or os.getenv("FILES_MAX_DIRS") or os.getenv("NEXTCLOUD_MAX_DIRS", "5000"))
    known = await rag_fetch_known(SOURCE, only_user=owner)
    state = load_state()
    seen = state.setdefault("_webdav", {}).setdefault(owner, {})
    live: set = set()
    n = 0
    try:
        files = []
        # A failed or truncated listing must never read as «everything was deleted»: any error aborts the pass
        # before the reconciliation below (the exception leaves `known` untouched).
        async for e in store.walk(base, max_dirs=max_dirs,
                                  skip_dir=lambda d: _is_excluded_path(d.doc_href or d.href), marker=MARKER):
            if e.is_dir or _is_excluded_path(e.doc_href or e.href) or not _is_supported(e.name):
                continue
            if _is_too_big(e.name, e.size):
                log.info(f"WebDAV: '{e.name}' skipped for size ({e.size} bytes)")
                continue
            files.append(e)
        log.info(f"WebDAV[{owner}]: {len(files)} file trovati")
        for e in files:
            doc_id, fname = e.doc_href or e.href, e.name
            live.add(doc_id)
            ftype = _file_ext(fname).lstrip(".") or "text"
            version = e.etag or f"{e.modified}|{e.size}"
            prev = seen.get(doc_id) or {}
            if version and prev.get("v") == version:
                if prev.get("st") in ("empty", "skipped-small") or (
                        prev.get("h") and is_known_unchanged(known, doc_id, prev["h"], owner)
                        and md_exists(SOURCE, fname, doc_id, owner)):
                    continue
            fd, tmp = tempfile.mkstemp(suffix=_file_ext(fname))
            os.close(fd)
            try:
                try:
                    size = await store.download_to(e.path, tmp)
                except StoreError as ex:
                    log.warning(f"WebDAV[{owner}]: '{fname}' non leggibile: {ex}")
                    continue
                if size < 500:
                    seen[doc_id] = {"v": version, "st": "skipped-small"}
                    continue
                with open(tmp, "rb") as fh:
                    raw = fh.read()
                if _is_media(fname):
                    h = hashlib.md5(raw).hexdigest()
                    if is_known_unchanged(known, doc_id, h, owner) and md_exists(SOURCE, fname, doc_id, owner):
                        seen[doc_id] = {"v": version, "h": h, "st": "ok"}
                        continue
                    text = await extract_media_file(tmp, fname)
                else:
                    h = _md5(raw.decode(errors="ignore"))
                    if is_known_unchanged(known, doc_id, h, owner) and md_exists(SOURCE, fname, doc_id, owner):
                        seen[doc_id] = {"v": version, "h": h, "st": "ok"}
                        continue
                    text = await extract_text(raw, fname)
                await evict_if_owner_changed(known, doc_id, owner, SOURCE)
                date = _http_date_to_iso(e.modified) if e.modified else ""
                write_markdown(text, SOURCE, fname, doc_id, h, ftype, user=owner)
                ok = await rag_ingest(text, SOURCE, fname, doc_id, ftype, content_hash=h, user=owner,
                                      ocr_metadata=OCR_METADATA.get(), doc_date=date,
                                      pages=PDF_PAGES.get() if fname.lower().endswith(".pdf") else None)
                seen[doc_id] = {"v": version, "h": h, "st": "ok" if text and len(text.strip()) >= 40 else "empty"}
                if ok:
                    n += 1
                    log.info(f"WebDAV RAG: '{fname}' → {owner} ({ftype})")
                    await enqueue_weekly_distill(SOURCE, fname, doc_id, h, owner, date)
            finally:
                if os.path.exists(tmp):
                    os.unlink(tmp)
        stale = set(known) - live
        for doc_id in stale:
            deleted = await rag_delete_known_owners(doc_id, SOURCE, known)
            delete_markdown(SOURCE, doc_id, owner)
            seen.pop(doc_id, None)
            log.info(f"WebDAV: deleted stale '{doc_id}' ({deleted} chunks)")
        for doc_id in set(seen) - live:
            seen.pop(doc_id, None)
        save_state(state)
        log.info(f"WebDAV[{owner}]: {n} nuovi/aggiornati, {len(stale)} eliminati")
    finally:
        await store.aclose()
