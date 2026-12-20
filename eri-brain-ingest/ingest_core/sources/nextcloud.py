# SPDX-License-Identifier: MPL-2.0
"""Nextcloud (WebDAV) source."""

import asyncio
import logging
import os
import xml.etree.ElementTree as ET
from urllib.parse import unquote, urlparse
from xml.sax.saxutils import escape

import httpx

from brain_core.scopes.labels import nc_folder_rules_apply
from ingest_core import config
from ingest_core.config import OCR_METADATA, PDF_PAGES, TLS_VERIFY
from ingest_core.distill import enqueue_weekly_distill
from ingest_core.extract import _download_to_temp, extract_text
from ingest_core.files import (
    EXCLUDED_TAGS,
    _file_ext,
    tags_excluded,
    tags_nodistill,
    _is_excluded_path,
    _is_media,
    _is_supported,
    _is_too_big,
    _skipped_big,
    _tagged_out,
    _nodistill,
    is_nodistill,
    mark_nodistill,
    delete_markdown,
    md_exists,
    write_markdown,
)
from ingest_core import extract_child
from ingest_core.extract_child import ExtractCrashed
from ingest_core.media import extract_media_file
from ingest_core.rag import (
    _enqueue_failures,
    evict_if_owner_changed,
    is_known_unchanged,
    rag_delete_known_owners,
    rag_fetch_known,
    rag_ingest,
)
from ingest_core.scopes import NC_SHARED_ACCOUNTS, connections, user_for_nc
from ingest_core.stale import stale_verdict
from ingest_core.state import load_state, save_state
from ingest_core.text import _http_date_to_iso, _md5, is_configured, md5_utf8_ignore_file
from ingest_core import outcome

from ingest_core import parity
log = logging.getLogger("ingest")

async def ingest_nextcloud():
    """One pass per linked Nextcloud account."""
    for account_owner, cfg in connections("nextcloud"):
        if not is_configured(cfg.get("url"), cfg.get("user"), cfg.get("password")):
            log.info(f"Nextcloud[{account_owner}]: non configurato, skip"); continue
        await outcome.per_account("Nextcloud", account_owner, _ingest_nextcloud_one(account_owner, cfg))

def _same_origin(url: str, base: str) -> bool:
    a, b = urlparse(url), urlparse(base)
    return bool(a.scheme and a.netloc) and (a.scheme, a.netloc.lower()) == (b.scheme, b.netloc.lower())

class PropfindError(RuntimeError):
    """The PROPFIND answer cannot be trusted as a listing. The walk stops: nothing is deleted on a
    listing nobody could read (a silently EMPTY listing used to read as "everything vanished")."""


_DAV = "{DAV:}"


def _ok_propstat(ps) -> bool:
    st = ps.find(_DAV + "status")
    return st is None or " 200" in (st.text or "")


def propfind_entries(body: str) -> list:
    """The `<response>` blocks of one PROPFIND answer, as the walk reads them (pure: golden vectors T2/T6).

    The answer is parsed as XML and the elements are matched by NAMESPACE (`DAV:`), never by the
    prefix the server happened to choose: `<d:response>`, `<D:response>` and `<response xmlns="DAV:">`
    are the same thing. (The regex this replaces matched only a prefixed name: a server that used the
    default namespace produced an EMPTY listing, and an empty listing meant "delete everything".)

    The href stays exactly as the server serialised it: it is the doc_id of 520k indexed chunks, so
    `&amp;` stays `&amp;` (the parsed text is re-escaped with the three characters XML requires
    escaped in text). Only `&quot;` is stripped from the ETag. `length`/`lastmodified` are the raw
    strings, or None when the property is absent. A property counts only inside a `200` propstat.
    Anything that is not a well-formed `DAV:` multistatus raises `PropfindError`."""
    try:
        root = ET.fromstring(body)
    except ET.ParseError as e:
        raise PropfindError(f"the PROPFIND answer is not well-formed XML: {e}") from e
    if root.tag != _DAV + "multistatus":
        raise PropfindError(f"the PROPFIND answer is not a DAV: multistatus (root `{root.tag}`)")
    out = []
    for resp in root.findall(_DAV + "response"):
        h = resp.find(_DAV + "href")
        if h is None or not (h.text or ""):
            continue
        props: dict = {}
        tags: list = []
        is_dir = False
        for ps in resp.findall(_DAV + "propstat"):
            if not _ok_propstat(ps):
                continue
            for prop in ps.findall(_DAV + "prop"):
                for el in prop:
                    local = el.tag.rsplit("}", 1)[-1]
                    if local == "resourcetype":
                        is_dir = is_dir or el.find(_DAV + "collection") is not None
                    elif local == "system-tags":
                        tags += [(t.text or "").strip().lower() for t in el
                                 if t.tag.rsplit("}", 1)[-1] == "system-tag"]
                    elif local not in props:
                        props[local] = el.text or ""
        out.append({"href": escape(h.text),
                    "etag": props.get("getetag", "").strip('"'),
                    "is_dir": is_dir,
                    "excluded_tag": bool(tags_excluded(tags)),
                    "nodistill_tag": bool(tags_nodistill(tags)),
                    "length": props.get("getcontentlength"),
                    "lastmodified": props.get("getlastmodified")})
    return out


EXTRACT_MAX_ATTEMPTS = int(os.getenv("INGEST_EXTRACT_MAX_ATTEMPTS", "3") or 3)


async def _extract(path: str, fname: str, media: bool = False) -> str:
    """Text of a downloaded file: in a limited child process (default), or in-process with
    INGEST_EXTRACT_ISOLATION=inline (rollback; the test suite patches `extract_text` here)."""
    if extract_child.isolation() == "inline":
        if media:
            return await extract_media_file(path, fname)
        with open(path, "rb") as f:
            data = f.read()
        return await extract_text(data, fname)
    return await extract_child.extract_file(path, fname, media=media)


async def _ingest_nextcloud_one(account_owner: str, cfg: dict):
    config.NC_URL, config.NC_USER = cfg["url"], cfg["user"]
    config.NC_PASS, config.NC_PATH = cfg["password"], cfg.get("path") or "/"
    known = await rag_fetch_known("nextcloud")
    # The Nextcloud doc_id is the WebDAV href, which already contains /files/<account>/:
    # accounts are therefore naturally separate. Restricting here is what keeps one account's
    # pass from declaring another account's documents obsolete - and deleting them.
    marker = f"/files/{config.NC_USER}/"
    known = {k: v for k, v in known.items() if marker in k}
    # Per-folder rules only on an account declared shared: on Alice's personal one a folder
    # called "Bob" stays Alice's.
    folder_rules = nc_folder_rules_apply(account_owner, NC_SHARED_ACCOUNTS, cfg)
    state = load_state()
    live_ids: set = set()
    n = 0
    try:
        nc_url   = config.NC_URL.rstrip("/")     # scheme kept: https stays https
        dav_base = f"{nc_url}/remote.php/dav/files/{config.NC_USER}{config.NC_PATH}"
        async with httpx.AsyncClient(timeout=60, auth=(config.NC_USER, config.NC_PASS), verify=TLS_VERIFY) as c:
            # Depth: infinity is often truncated/denied by WebDAV servers and can
            # consume huge XML buffers. Walk collections with bounded Depth: 1.
            # getlastmodified is needed by the distiller: without it, valid_from ends up being the
            # INGEST date instead of the document's date. Verified in the field: all nextcloud
            # candidates had an empty source_date, because whoever queued them had no date to pass.
            # `nc:system-tags` travels in the SAME response: asking for the tag costs no extra request.
            # Namespace `nc:` (nextcloud.org/ns), not `oc:` - verified against a real Nextcloud server:
            # `oc:system-tags` comes back in a 404 propstat even when the tag is there, while
            # `nc:system-tags` comes back 200 with the list. The pitfall is silent, because a missing
            # property reads as "no tags".
            propfind = (b'<?xml version="1.0"?><d:propfind xmlns:d="DAV:" '
                        b'xmlns:nc="http://nextcloud.org/ns"><d:prop>'
                        b'<d:getetag/><d:resourcetype/><d:getlastmodified/>'
                        b'<nc:system-tags/></d:prop></d:propfind>')
            etags: dict = {}
            lastmod: dict = {}
            recorder = parity.Recorder("nextcloud", config.NC_USER)
            _nodistill.clear()
            queue, seen = [dav_base], set()
            max_dirs = int(os.getenv("NEXTCLOUD_MAX_DIRS", "5000"))
            while queue:
                current = queue.pop(0)
                key = current.rstrip("/")
                if key in seen:
                    continue
                seen.add(key)
                if len(seen) > max_dirs:
                    raise RuntimeError(f"Nextcloud directory limit exceeded ({max_dirs})")
                r = await c.request("PROPFIND", current,
                    headers={"Depth": "1", "Content-Type": "application/xml"}, content=propfind)
                recorder.record("PROPFIND", urlparse(current).path, r.status_code, r.text)
                if r.status_code not in (207, 200):
                    raise RuntimeError(f"Nextcloud PROPFIND {current}: HTTP {r.status_code}")
                for entry in propfind_entries(r.text):
                    href = entry["href"]
                    if not href.startswith("/") or href.startswith("//"):
                        # An absolute href to another origin would get the
                        # Basic credentials of this account: only same-origin
                        # paths are followed.
                        if _same_origin(href, nc_url):
                            href = urlparse(href).path
                        else:
                            log.warning(f"Nextcloud: href outside {nc_url} ignored: {href[:120]}")
                            continue
                    etag = entry["etag"]
                    is_dir = entry["is_dir"]
                    if entry["excluded_tag"]:
                        # A tag set by the user counts as much as a path in the list: prune here, before
                        # descending or downloading.
                        _tagged_out.append(unquote(href))
                        continue
                    if entry["nodistill_tag"]:
                        # indexed as usual, only kept out of the distiller (a folder covers its subtree)
                        mark_nodistill(href, is_dir)
                    if is_dir:
                        # Excluding the folder HERE means never descending into it
                        # at all: it is not enumerated, not downloaded, not
                        # embedded. Much more effective than filtering the files
                        # one by one downstream.
                        if href.rstrip("/") != current.rstrip("/") and not _is_excluded_path(href):
                            queue.append(f"{nc_url}{href}")
                    elif _is_excluded_path(href):
                        continue
                    elif _is_supported(href.split('/')[-1]):
                        # The size cap applies HERE, not downstream: discarding
                        # before downloading avoids transferring and embedding
                        # hundreds of MB only to throw them away.
                        # `getcontentlength` is in the same PROPFIND response, so
                        # it costs no extra request. If missing, let it pass.
                        nome = href.split('/')[-1]
                        if entry["length"] is not None and _is_too_big(nome, entry["length"]):
                            _skipped_big.append((nome, int(entry["length"])))
                            continue
                        etags[href] = etag
                        if entry["lastmodified"] is not None:
                            lastmod[href] = _http_date_to_iso(entry["lastmodified"])
            files = list(etags)
            if _skipped_big:
                # A file skipped in SILENCE is indistinguishable from a file never seen: it must be
                # reported, with name and size, otherwise the day something important gets skipped nobody
                # notices.
                tot = sum(s for _, s in _skipped_big) / (1024 * 1024)
                primi = ', '.join(f"{n} ({s/(1024*1024):.0f} MB)" for n, s in _skipped_big[:5])
                log.info(f"Nextcloud: {len(_skipped_big)} file saltati per dimensione "
                         f"({tot:.0f} MB totali) — {primi}")
                _skipped_big.clear()
            if _tagged_out:
                # Same reason: if a tag takes a folder out of play, it must show up in the log.
                # Otherwise a tag put by mistake on an important folder makes it vanish without anything
                # saying so.
                primi = ', '.join(_tagged_out[:5])
                log.info(f"Nextcloud: {len(_tagged_out)} percorsi esclusi dal tag "
                         f"{'/'.join(EXCLUDED_TAGS)} — {primi}")
                _tagged_out.clear()

            ext_counts: dict = {}
            for h in files:
                e = _file_ext(h.split('/')[-1])
                ext_counts[e] = ext_counts.get(e, 0) + 1
            summary = ' '.join(f"{e.lstrip('.')}={v}"
                               for e, v in sorted(ext_counts.items()))
            log.info(f"Nextcloud: {len(files)} file trovati — {summary}")

            for href in files:
                live_ids.add(href)
                file_url = f"{nc_url}{href}"
                fname = href.split('/')[-1]
                ftype = _file_ext(fname).lstrip('.') or "text"
                owner = user_for_nc(href, account_owner, apply_rules=folder_rules)

                # etag unchanged since last cycle → skip the download entirely,
                # as long as the work it represents was actually completed
                # (markdown written + indexed under the right owner, or
                # marked permanently empty)
                etag = etags.get(href, "")
                prev = state.get(f"nc:{href}", {})
                previous_version = prev.get("source_version", prev.get("etag", ""))
                if etag and previous_version == etag:
                    same_owner = owner in known.get(href, {})
                    if prev.get("status") in ("empty", "skipped-small") or (same_owner and md_exists("nextcloud", fname, href, owner)):
                        continue

                tmp_path = ""
                if prev.get("status") == "extract-failed" and previous_version == etag \
                        and prev.get("attempts", 0) >= EXTRACT_MAX_ATTEMPTS:
                    continue        # killed the extractor on every try: wait for a new version of the file
                try:
                    tmp_path, size, file_hash, status = await _download_to_temp(c, file_url, _file_ext(fname))
                    if status != 200:
                        continue
                    if size < 500:
                        log.debug(f"Nextcloud: skip '{fname}' ({size} bytes < 500)")
                        # An intentional small-file skip is complete for this ETag.
                        state[f"nc:{href}"] = {"source_version": etag, "status": "skipped-small"}
                        continue

                    if _is_media(fname):
                        h = file_hash
                        if is_known_unchanged(known, href, h, owner) and md_exists("nextcloud", fname, href, owner):
                            log.debug(f"Nextcloud: '{fname}' unchanged, skip")
                            # The etag is new but the bytes are not. Store it
                            # anyway, otherwise the hash skip saves the
                            # indexing but not the download: Nextcloud changes
                            # the etag on every write even when the content is
                            # unchanged, and the file would be re-downloaded
                            # every cycle forever. On a PDF going through OCR
                            # that is real GPU work, every six hours.
                            state[f"nc:{href}"] = {"source_version": etag,
                                                   "content_hash": h, "status": "ok"}
                            continue
                        text = await _extract(tmp_path, fname, media=True)
                    else:
                        # Same hash as `_md5(bytes.decode(errors='ignore'))`, streamed from the temp file: the
                        # resident process no longer holds the whole file twice (bytes + str) to compute it.
                        h = await asyncio.to_thread(md5_utf8_ignore_file, tmp_path)
                        if is_known_unchanged(known, href, h, owner) and md_exists("nextcloud", fname, href, owner):
                            log.debug(f"Nextcloud: '{fname}' unchanged, skip")
                            # Same reason as the media branch above: without
                            # this line the stored etag stays the old one and
                            # the next cycle downloads again.
                            state[f"nc:{href}"] = {"source_version": etag,
                                                   "content_hash": h, "status": "ok"}
                            continue
                        text = await _extract(tmp_path, fname)

                    await evict_if_owner_changed(known, href, owner, "nextcloud")
                    write_markdown(text, "nextcloud", fname, href, h, ftype, user=owner)
                    ok = await rag_ingest(text, "nextcloud", fname, href, ftype,
                                          content_hash=h, user=owner, ocr_metadata=OCR_METADATA.get(),
                                          doc_date=lastmod.get(href, ""),
                                          pages=PDF_PAGES.get() if fname.lower().endswith('.pdf') else None)
                    state[f"nc:{href}"] = {"source_version": etag, "content_hash": h,
                        "status": "ok" if text and len(text.strip()) >= 40 else "empty"}
                    if ok:
                        n += 1
                        log.info(f"Nextcloud RAG: '{fname}' → {owner} ({ftype})")
                        if is_nodistill(href):
                            log.info(f"Nextcloud: '{fname}' is tagged nodistill, indexed but not distilled")
                        else:
                            await enqueue_weekly_distill("nextcloud", fname, href, h, owner, lastmod.get(href, ""))
                except ExtractCrashed as e:
                    # A limit hit, a parser crash or a timeout killed the child, not the ingest. Retried on the next
                    # cycles; after EXTRACT_MAX_ATTEMPTS it waits for a new ETag, like an `empty` file.
                    attempts = (prev.get("attempts", 0) + 1) if prev.get("status") == "extract-failed" else 1
                    state[f"nc:{href}"] = {"source_version": etag, "status": "extract-failed", "attempts": attempts}
                    log.error(f"Nextcloud: '{fname}' not extracted ({e}), attempt {attempts}/{EXTRACT_MAX_ATTEMPTS}")
                    # a document left out of the index: the source is `degraded`, with the reason, not `complete`
                    _enqueue_failures.append((href, f"extraction: {e}"[:200]))
                finally:
                    if tmp_path and os.path.exists(tmp_path):
                        os.unlink(tmp_path)
        await extract_child.close()
        stale = set(known) - live_ids
        # Reaching this line means every PROPFIND of the walk answered and parsed (anything else
        # raised above): the traversal is complete. The breaker still refuses a mass disappearance.
        allowed, why = stale_verdict(len(known), len(stale), complete=True)
        if not allowed:
            log.error(f"Nextcloud[{account_owner}]: NOT deleting {len(stale)} stale documents: {why}")
            outcome.failed(f"Nextcloud: stale deletion refused ({why})")
            stale = set()
        for doc_id in stale:
            deleted = await rag_delete_known_owners(doc_id, "nextcloud", known)
            delete_markdown("nextcloud", doc_id)
            state.pop(f"nc:{doc_id}", None)
            log.info(f"Nextcloud: deleted stale '{doc_id}' ({deleted} chunks)")
        save_state(state)
        log.info(f"Nextcloud[{account_owner}]: {n} nuovi/aggiornati, {len(stale)} eliminati")
    except Exception as e:
        outcome.failed(f"Nextcloud error: {e}")
