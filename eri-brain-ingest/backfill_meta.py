#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Backfill `doc_date`/`meta` on documents already indexed (SPEC §119.3).

WHY THIS EXISTS. `rag_ingest` (see ingest.py) only sends `doc_date`/`meta` on
an INGEST call, and the normal cycle skips a document entirely once it is
unchanged (`is_known_unchanged`) — that is the whole point of the change
detection, and it must stay that way. Without this script, every document
ingested before SPEC §119 landed stays dateless forever: nothing re-visits an
unchanged document to add a field to it. This script is the one-time (or
occasional) catch-up, and it is deliberately narrow: it NEVER re-ingests and
NEVER re-embeds. It only ever calls `PATCH /v1/documents/meta`, which writes
onto the existing chunks in place.

WHAT IT DOES NOT TOUCH. Monica is NOT backfilled here — a contact or an
activity has no date recoverable without one Monica API call per document
(the contact/activity id is not derivable from the RAG doc_id alone the way
it is for the day-based sources), and that is a lot more load on Monica than
this script's job warrants. If Monica ever needs it, that is a separate,
smaller script.

HOW DATES ARE FOUND, PER SOURCE — none of this downloads document content
(except calendar, one short chunk):
  * immich / dawarich / wearables: the day is the LAST 10 characters of the
    doc_id (`immich-YYYY-MM-DD`, `dawarich-YYYY-MM-DD`, `wearables-YYYY-MM-DD`).
  * calendar: `GET /v1/document?doc_id=&user_id=&source=calendar` and a
    `Date: YYYY-MM-DD` line in the first chunk; if that is missing, the
    trailing 8-digit occurrence suffix in the doc_id (`calendar-<uid>-<occ8>`).
  * paperless: `GET /api/documents/` (paged) on the Paperless API itself,
    mapped through the same correspondent/document_type id→name tables
    `ingest_paperless` builds, keyed by `paperless:<id>`.
  * nextcloud: the doc_id IS the WebDAV href. Known hrefs are grouped by
    parent directory and each directory gets exactly ONE `PROPFIND Depth: 1`
    asking only `getlastmodified` — not one request per file.

USAGE (run inside the eri-brain-ingest container, at night; it talks to the real
Paperless/Nextcloud APIs and to eri-rag-api, nothing else):

    docker exec <eri-brain-ingest container> python backfill_meta.py --dry-run
    docker exec <eri-brain-ingest container> python backfill_meta.py
    docker exec <eri-brain-ingest container> python backfill_meta.py --source paperless nextcloud
    docker exec <eri-brain-ingest container> python backfill_meta.py --batch 50 --sleep 1

Always run `--dry-run` first and read the summary (documents seen, items that
would be sent, how many have neither a date nor meta) before running for
real. After a real run, check `updated_chunks` in the log: 0 across the board
on a second run is the sign that it is idempotent and safe to schedule again.
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import re
import sys
import time

import httpx

import ingest  # safe: ingest.py only starts the scheduler under `__main__`

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("backfill_meta")

DAY_RE = re.compile(r"(\d{4}-\d{2}-\d{2})$")
OCCURRENCE_RE = re.compile(r"-(\d{8})$")
CALENDAR_DATE_LINE_RE = re.compile(r"^Date: (\d{4}-\d{2}-\d{2})$", re.M)

# Monica is intentionally excluded (see module docstring).
ALL_SOURCES = ("paperless", "nextcloud", "calendar", "immich", "dawarich", "wearables")


# ── eri-rag-api: the only writes this script performs ──────────────────────

async def _rag_sources(user_id: str, source: str) -> list:
    async with httpx.AsyncClient(timeout=30, headers=ingest._REST_H) as c:
        r = await c.get(f"{ingest.RAG_API}/v1/sources",
                        params={"user_id": user_id, "source": source})
        r.raise_for_status()
        return r.json().get("sources", [])


async def _rag_document_head(user_id: str, doc_id: str, source: str) -> str:
    """First chunk's text, or '' — used only by the calendar lookup."""
    async with httpx.AsyncClient(timeout=30, headers=ingest._REST_H) as c:
        r = await c.get(f"{ingest.RAG_API}/v1/document",
                        params={"doc_id": doc_id, "user_id": user_id, "source": source})
        if r.status_code != 200:
            return ""
        chunks = r.json().get("chunks", [])
        return chunks[0]["text"] if chunks else ""


async def _rag_patch(items: list) -> dict:
    """The only route this script ever writes through: no /v1/ingest, no
    /v1/jobs/ingest — this never re-embeds anything."""
    async with httpx.AsyncClient(timeout=60, headers=ingest._REST_H) as c:
        r = await c.patch(f"{ingest.RAG_API}/v1/documents/meta", json={"items": items})
        r.raise_for_status()
        return r.json()


# ── per-source date/meta derivation ─────────────────────────────────────────

async def _collect_day_based(source: str) -> tuple[int, list[dict]]:
    """immich / dawarich / wearables: the day is the doc_id's own suffix."""
    seen, items = 0, []
    for user in ingest.all_users():
        docs = await _rag_sources(user, source)
        seen += len(docs)
        for d in docs:
            m = DAY_RE.search(d["doc_id"])
            if not m:
                continue
            items.append({"user_id": user, "source": source,
                          "doc_id": d["doc_id"], "doc_date": m.group(1)})
    return seen, items


async def _collect_calendar() -> tuple[int, list[dict]]:
    seen, items = 0, []
    for user in ingest.all_users():
        docs = await _rag_sources(user, "calendar")
        seen += len(docs)
        for d in docs:
            day = ""
            try:
                head = await _rag_document_head(user, d["doc_id"], "calendar")
                m = CALENDAR_DATE_LINE_RE.search(head)
                if m:
                    day = m.group(1)
            except Exception as e:
                log.warning(f"calendar: /v1/document failed for '{d['doc_id']}': {e}")
            if not day:
                m = OCCURRENCE_RE.search(d["doc_id"])
                if m:
                    raw = m.group(1)
                    day = f"{raw[0:4]}-{raw[4:6]}-{raw[6:8]}"
            if day:
                items.append({"user_id": user, "source": "calendar",
                              "doc_id": d["doc_id"], "doc_date": day})
    return seen, items


async def _collect_paperless() -> tuple[int, list[dict]]:
    if not ingest.is_configured(ingest.PAPERLESS_URL, ingest.PAPERLESS_TOKEN):
        log.info("paperless: non configurato, skip")
        return 0, []
    seen, items = 0, []
    # The same per-document inventory as the day-based sources, but the
    # user_id each doc_id is actually indexed under: Paperless routes by
    # owner/tags, and that routing already happened at ingest time, so a
    # single doc_id can only be under one user's /v1/sources.
    owners_by_doc: dict[str, str] = {}
    for user in ingest.all_users():
        for d in await _rag_sources(user, "paperless"):
            owners_by_doc[d["doc_id"]] = user
    seen = len(owners_by_doc)
    if not owners_by_doc:
        return 0, []
    headers = {"Authorization": f"Token {ingest.PAPERLESS_TOKEN}",
               "Accept": "application/json; version=9"}
    async with httpx.AsyncClient(timeout=30, base_url=ingest.PAPERLESS_URL,
                                 verify=ingest.TLS_VERIFY) as c:
        try:
            correspondent_names = await ingest._paperless_names(c, headers, "/api/correspondents/")
            document_type_names = await ingest._paperless_names(c, headers, "/api/document_types/")
        except Exception as e:
            log.warning(f"paperless: correspondent/document_type fetch failed ({e}); "
                        "proseguo solo con le date")
            correspondent_names, document_type_names = {}, {}
        url = "/api/documents/?page_size=100&fields=id,created,correspondent,document_type"
        while url:
            r = await c.get(url, headers=headers)
            r.raise_for_status()
            data = r.json()
            for doc in data.get("results", []):
                doc_id = f"paperless:{doc.get('id', '')}"
                user = owners_by_doc.get(doc_id)
                if not user:
                    continue  # not (or no longer) indexed under any user
                meta = {}
                corr = correspondent_names.get(doc.get("correspondent"))
                dtype = document_type_names.get(doc.get("document_type"))
                if corr: meta["correspondent"] = corr
                if dtype: meta["document_type"] = dtype
                item = {"user_id": user, "source": "paperless", "doc_id": doc_id}
                day = ingest._iso_day(doc.get("created") or "")
                if day: item["doc_date"] = day
                if meta: item["meta"] = meta
                if "doc_date" in item or "meta" in item:
                    items.append(item)
            nxt = data.get("next") or ""
            from urllib.parse import urlparse
            url = (urlparse(nxt).path + ("?" + urlparse(nxt).query if urlparse(nxt).query else "")) if nxt else ""
    return seen, items


_NC_PROPFIND = (b'<?xml version="1.0"?><d:propfind xmlns:d="DAV:">'
               b'<d:prop><d:getlastmodified/></d:prop></d:propfind>')


async def _collect_nextcloud() -> tuple[int, list[dict]]:
    """One PROPFIND Depth:1 per DIRECTORY, not per file (SPEC task 3)."""
    docs_by_user: dict[str, list[dict]] = {}
    seen = 0
    for user in ingest.all_users():
        docs = await _rag_sources(user, "nextcloud")
        seen += len(docs)
        docs_by_user[user] = docs

    items: list[dict] = []
    for owner, cfg in ingest.connections("nextcloud"):
        if not ingest.is_configured(cfg.get("url"), cfg.get("user"), cfg.get("password")):
            continue
        nc_url = cfg["url"].rstrip("/")
        marker = f"/files/{cfg['user']}/"
        # (user_id, doc) pairs whose href belongs to THIS account, across all
        # brain users it may route to.
        pairs = [(u, d) for u, docs in docs_by_user.items() for d in docs
                if marker in d["doc_id"]]
        if not pairs:
            continue
        by_dir: dict[str, list[tuple[str, dict]]] = {}
        for u, d in pairs:
            parent = d["doc_id"].rsplit("/", 1)[0] + "/"
            by_dir.setdefault(parent, []).append((u, d))
        lastmod: dict[str, str] = {}
        async with httpx.AsyncClient(timeout=60, auth=(cfg["user"], cfg["password"]),
                                     verify=ingest.TLS_VERIFY) as c:
            for parent in by_dir:
                try:
                    r = await c.request("PROPFIND", f"{nc_url}{parent}",
                        headers={"Depth": "1", "Content-Type": "application/xml"},
                        content=_NC_PROPFIND)
                except Exception as e:
                    log.warning(f"nextcloud[{owner}]: PROPFIND {parent} failed: {e}")
                    continue
                if r.status_code == 404:
                    continue
                if r.status_code not in (200, 207):
                    log.warning(f"nextcloud[{owner}]: PROPFIND {parent}: HTTP {r.status_code}")
                    continue
                for block in re.findall(r'<[^:]*:response>(.*?)</[^:]*:response>', r.text, re.DOTALL):
                    m_href = re.search(r'<[^:]*:href>([^<]+)</[^:]*:href>', block)
                    m_lm = re.search(r'<[^:]*:getlastmodified>([^<]*)</[^:]*:getlastmodified>', block)
                    if m_href and m_lm:
                        lastmod[m_href.group(1)] = ingest._http_date_to_iso(m_lm.group(1))
        for u, d in pairs:
            day = lastmod.get(d["doc_id"], "")
            if day:
                items.append({"user_id": u, "source": "nextcloud",
                             "doc_id": d["doc_id"], "doc_date": day})
    return seen, items


COLLECTORS = {
    "immich": lambda: _collect_day_based("immich"),
    "dawarich": lambda: _collect_day_based("dawarich"),
    "wearables": lambda: _collect_day_based("wearables"),
    "calendar": _collect_calendar,
    "paperless": _collect_paperless,
    "nextcloud": _collect_nextcloud,
}


# ── batching and reporting ──────────────────────────────────────────────────

async def _apply(source: str, seen: int, items: list[dict], *,
                 dry_run: bool, batch: int, sleep: float) -> None:
    without = seen - len(items)
    if dry_run:
        log.info(f"[{source}] DRY-RUN: {seen} documenti visti, {len(items)} da aggiornare, "
                 f"{without} senza data/meta — nessuna scrittura")
        for item in items[:5]:
            log.info(f"[{source}]   esempio: {item.get('doc_id')} doc_date={item.get('doc_date', '')} "
                     f"meta={item.get('meta', {})}")
        return
    sent = updated_docs = updated_chunks = 0
    for i in range(0, len(items), batch):
        chunk = items[i:i + batch]
        resp = await _rag_patch(chunk)
        sent += len(chunk)
        updated_docs += resp.get("updated_documents", 0)
        updated_chunks += resp.get("updated_chunks", 0)
        log.info(f"[{source}] batch {i // batch + 1}: {len(chunk)} inviati, "
                 f"{resp.get('updated_documents', 0)} documenti aggiornati, "
                 f"{resp.get('updated_chunks', 0)} chunk")
        if sleep:
            await asyncio.sleep(sleep)
    log.info(f"[{source}] SOMMARIO: {seen} visti, {sent} inviati, "
             f"{updated_docs} documenti aggiornati, {updated_chunks} chunk, "
             f"{without} senza data/meta")


async def run(sources: list[str], *, dry_run: bool, batch: int, sleep: float) -> None:
    for source in sources:
        collector = COLLECTORS[source]
        try:
            seen, items = await collector()
        except Exception as e:
            log.error(f"[{source}] raccolta fallita: {e}")
            continue
        await _apply(source, seen, items, dry_run=dry_run, batch=batch, sleep=sleep)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--source", nargs="+", choices=ALL_SOURCES, default=list(ALL_SOURCES),
                  help="sorgenti da aggiornare (default: tutte tranne monica)")
    p.add_argument("--dry-run", action="store_true",
                  help="mostra solo il sommario e alcuni esempi, non scrive niente")
    p.add_argument("--batch", type=int, default=100, help="elementi per chiamata PATCH (<=200)")
    p.add_argument("--sleep", type=float, default=0.5, help="pausa in secondi fra un batch e il successivo")
    args = p.parse_args(argv)
    batch = max(1, min(args.batch, 200))
    t0 = time.time()
    asyncio.run(run(args.source, dry_run=args.dry_run, batch=batch, sleep=args.sleep))
    log.info(f"Fatto in {time.time() - t0:.1f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
