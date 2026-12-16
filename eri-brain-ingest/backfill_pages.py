#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Backfill `page_start`/`page_end` on PDF chunks already indexed (SPEC §156).

WHY. New and changed PDFs get their pages at ingestion. The documents indexed
before that keep none, because an unchanged document is never re-ingested (and
must not be: re-embedding the corpus costs hours of GPU for nothing). This
script adds the pages WITHOUT re-embedding: it reads the PDF again, splits its
text by page, finds each existing chunk in it by its words (pages.py) and
writes the two numbers through `PATCH /v1/documents/pages` — text, embedding
and content_hash stay as they are.

WHAT. Nextcloud `.pdf` files with a text layer (the file is downloaded once,
one at a time) and Paperless PDFs (one page: no download at all; otherwise its
archived PDF). Nextcloud PDFs that were indexed through OCR have no text
layer: they are skipped unless `--ocr` is given, which sends their first 10
pages to ocr-proxy again (CPU, ~12 s a page).

GENTLE. One document at a time, `nice 19` and idle I/O class, a pause between
documents (`--sleep`), downloads capped (`--max-mb`). Resumable: a document
whose chunks all have pages is skipped, so a stopped run continues where it
was; documents that could not be matched are remembered in `--state` (with
their content_hash, so a re-indexed version is tried again).

USAGE (inside the eri-brain-ingest container, ideally at night):

    docker exec eri-brain-ingest python backfill_pages.py --dry-run --limit 20
    docker exec eri-brain-ingest python backfill_pages.py --limit 3
    docker exec eri-brain-ingest python backfill_pages.py                # everything
    docker exec eri-brain-ingest python backfill_pages.py --source paperless
    docker exec eri-brain-ingest python backfill_pages.py --doc-id paperless:12
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import re
import subprocess
import sys
import time
from typing import Optional
from urllib.parse import unquote

import httpx

import ingest  # safe: ingest.py only starts the scheduler under `__main__`
import pages as page_map

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("backfill_pages")
logging.getLogger("httpx").setLevel(logging.WARNING)      # one line per request otherwise

SOURCES = ("nextcloud", "paperless")
_NC_USER = re.compile(r"/remote\.php/dav/files/([^/]+)/")


def be_gentle() -> None:
    """Lowest CPU priority and the idle I/O class (best effort)."""
    try:
        os.nice(19)
    except OSError:
        pass
    try:
        subprocess.run(["ionice", "-c", "3", "-p", str(os.getpid())], check=False,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
    except (OSError, subprocess.SubprocessError):
        pass


# ── eri-rag-api ──────────────────────────────────────────────────────────────

async def _rag(c: httpx.AsyncClient, method: str, path: str, **kw):
    r = await c.request(method, f"{ingest.RAG_API}{path}", **kw)
    r.raise_for_status()
    return r.json()


async def inventory(c, sources, doc_ids) -> list[dict]:
    """[{user_id, source, doc_id, content_hash, chunks}] of the PDFs to look at."""
    out = []
    for user in ingest.all_users():
        for source in sources:
            d = await _rag(c, "GET", "/v1/sources", params={"user_id": user, "source": source})
            for s in d.get("sources", []):
                did = s.get("doc_id") or ""
                if doc_ids and did not in doc_ids:
                    continue
                if source == "nextcloud" and not did.lower().endswith(".pdf"):
                    continue
                out.append({"user_id": user, "source": source, "doc_id": did,
                            "content_hash": s.get("content_hash") or "", "chunks": s.get("chunks", 0)})
    return out


# ── the PDF, page by page ───────────────────────────────────────────────────

async def _download(c: httpx.AsyncClient, url: str, cap: int, **kw) -> Optional[bytes]:
    buf = bytearray()
    async with c.stream("GET", url, timeout=180, **kw) as r:
        if r.status_code != 200:
            log.info(f"   download HTTP {r.status_code}")
            return None
        async for part in r.aiter_bytes():
            buf.extend(part)
            if len(buf) > cap:
                log.info(f"   oltre {cap >> 20} MB, salto")
                return None
    return bytes(buf)


async def _pdf_pages(data: bytes, name: str, ocr: bool) -> tuple[Optional[list], str]:
    """(pages, why-not). Text layer first, the same extractor as ingestion."""
    from extractors import pdf as pdfx
    texts = await asyncio.to_thread(pdfx.page_texts, data)
    chars = sum(len(t.strip()) for t in texts) / max(len(texts), 1)
    if chars >= ingest.PDF_CHARS_PER_PAGE:
        return [(i + 1, t) for i, t in enumerate(texts)], ""
    if not ocr:
        return None, "senza testo (OCR): serve --ocr"
    await ingest.extract_pdf(data, name)        # same task: PDF_PAGES is ours
    got = ingest.PDF_PAGES.get()
    return (got or None), ("" if got else "OCR vuoto")


class Stores:
    def __init__(self, max_bytes: int):
        self.max_bytes = max_bytes
        self.nc = {str(cfg.get("user") or ""): cfg for _o, cfg in ingest.connections("nextcloud")
                   if ingest.is_configured(cfg.get("url"), cfg.get("user"), cfg.get("password"))}
        self._pl_meta: Optional[dict] = None

    async def paperless_meta(self) -> dict:
        """{doc_id: {mime_type, page_count, archived_file_name}}, one paged listing."""
        if self._pl_meta is not None:
            return self._pl_meta
        self._pl_meta = {}
        if not ingest.is_configured(ingest.PAPERLESS_URL, ingest.PAPERLESS_TOKEN):
            return self._pl_meta
        h = {"Authorization": f"Token {ingest.PAPERLESS_TOKEN}", "Accept": "application/json; version=9"}
        async with httpx.AsyncClient(timeout=60, base_url=ingest.PAPERLESS_URL, verify=ingest.TLS_VERIFY) as c:
            url = "/api/documents/?page_size=100&fields=id,mime_type,page_count,archived_file_name"
            while url:
                r = await c.get(url, headers=h)
                r.raise_for_status()
                d = r.json()
                for doc in d.get("results", []):
                    self._pl_meta[f"paperless:{doc.get('id')}"] = doc
                nxt = d.get("next") or ""
                url = nxt[nxt.index("/api/"):] if "/api/" in nxt else ""
        return self._pl_meta

    async def pages_of(self, item: dict, chunks: list, ocr: bool) -> tuple[Optional[list], str]:
        did = item["doc_id"]
        if item["source"] == "paperless":
            meta = (await self.paperless_meta()).get(did)
            if not meta:
                return None, "non in Paperless"
            if meta.get("page_count") == 1:
                return [(1, "\n".join(c["text"] for c in chunks))], ""
            if meta.get("mime_type") != "application/pdf" and not meta.get("archived_file_name"):
                return None, "non e' un PDF"
            h = {"Authorization": f"Token {ingest.PAPERLESS_TOKEN}"}
            async with httpx.AsyncClient(base_url=ingest.PAPERLESS_URL, verify=ingest.TLS_VERIFY) as c:
                data = await _download(c, f"/api/documents/{did.split(':', 1)[1]}/download/", self.max_bytes,
                                       headers=h)
            if not data:
                return None, "download non riuscito"
            from extractors import pdf as pdfx
            texts = await asyncio.to_thread(pdfx.page_texts, data)
            return [(i + 1, t) for i, t in enumerate(texts)], ""
        m = _NC_USER.search(did)
        cfg = self.nc.get(unquote(m.group(1))) if m else None
        if not cfg:
            return None, "nessun account Nextcloud per il percorso"
        async with httpx.AsyncClient(auth=(cfg["user"], cfg["password"]), verify=ingest.TLS_VERIFY) as c:
            data = await _download(c, cfg["url"].rstrip("/") + did, self.max_bytes)
        if not data:
            return None, "download non riuscito"
        return await _pdf_pages(data, did.rsplit("/", 1)[-1], ocr)


# ── chunks → pages ──────────────────────────────────────────────────────────

def map_chunks(chunks: list, pdf_pages: list) -> list[Optional[tuple[int, int]]]:
    """(page_start, page_end) per chunk; a chunk not found between two found
    ones gets the pages between them (it sits there: chunks are in order)."""
    full = "\n".join(t for _n, t in pdf_pages)
    got = page_map.locate_chunks(full, pdf_pages, [c["text"] for c in chunks])
    last = max(n for n, _t in pdf_pages)
    for i, g in enumerate(got):
        if g is not None:
            continue
        prev = next((got[j] for j in range(i - 1, -1, -1) if got[j]), None)
        nxt = next((got[j] for j in range(i + 1, len(got)) if got[j]), None)
        if prev and nxt and prev[1] <= nxt[0] and nxt[0] - prev[1] <= 1:
            got[i] = (prev[1], nxt[0])
        elif prev is None and nxt and nxt[0] == 1:
            got[i] = (1, 1)                      # before the first page found: still page 1
        elif nxt is None and prev and prev[1] == last:
            got[i] = (last, last)                # after the last page found: still the last
    return got


def load_state(path: str) -> dict:
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_state(path: str, state: dict) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(state, f)
    os.replace(tmp, path)


async def run(args) -> int:
    be_gentle()
    try:
        ingest.refresh_shared_config()       # Paperless credentials from the registry
    except Exception as e:  # noqa: BLE001 — the env values remain
        log.info(f"registro connettori non letto ({e}): uso l'ambiente")
    stores = Stores(args.max_mb * 1024 * 1024)
    state = {} if args.dry_run else load_state(args.state)
    totals = {"docs": 0, "done_before": 0, "written": 0, "chunks": 0, "skipped": 0, "unmatched": 0}
    async with httpx.AsyncClient(timeout=120, headers=ingest._REST_H) as rag:
        items = await inventory(rag, args.source, set(args.doc_id or []))
        log.info(f"{len(items)} PDF in elenco ({', '.join(args.source)})")
        t0 = time.time()
        for n, item in enumerate(items, 1):
            if args.limit and totals["docs"] >= args.limit:
                break
            key = f"{item['user_id']}\x1f{item['source']}\x1f{item['doc_id']}"
            if state.get(key) == item["content_hash"]:
                totals["skipped"] += 1
                continue
            t = time.time()
            try:
                doc = await _rag(rag, "GET", "/v1/document", params={
                    "doc_id": item["doc_id"], "user_id": item["user_id"], "source": item["source"]})
            except httpx.HTTPError as e:
                log.warning(f"[{n}/{len(items)}] {item['doc_id']}: documento non letto ({e})")
                continue
            chunks = doc.get("chunks") or []
            if chunks and all(isinstance(c.get("page_start"), int) for c in chunks):
                totals["done_before"] += 1
                continue
            totals["docs"] += 1
            try:
                pdf_pages, why = await stores.pages_of(item, chunks, args.ocr)
            except Exception as e:  # noqa: BLE001 — one bad file never stops the run
                pdf_pages, why = None, f"errore {type(e).__name__}: {e}"
            if not pdf_pages:
                totals["unmatched"] += 1
                log.info(f"[{n}/{len(items)}] {item['source']} {item['doc_id']}: salto ({why})")
                if not args.dry_run and "--ocr" not in why:
                    state[key] = item["content_hash"]
                    save_state(args.state, state)
                continue
            got = map_chunks(chunks, pdf_pages)
            found = [(c, g) for c, g in zip(chunks, got) if g]
            cover = len(found) / max(len(chunks), 1)
            line = (f"[{n}/{len(items)}] {item['source']} {item['doc_id']}: {len(found)}/{len(chunks)} chunk "
                    f"su {len(pdf_pages)} pagine ({cover:.0%}), {time.time() - t:.1f}s")
            if cover < args.min_coverage:
                totals["unmatched"] += 1
                log.info(line + f" — sotto il {args.min_coverage:.0%}, non scrivo")
                if not args.dry_run:
                    state[key] = item["content_hash"]
                    save_state(args.state, state)
                continue
            if args.dry_run:
                ex = ", ".join(f"#{c['index']}→p.{g[0]}" + (f"-{g[1]}" if g[1] > g[0] else "")
                               for c, g in found[:4])
                log.info(line + f" — DRY-RUN, esempi {ex}")
                totals["chunks"] += len(found)
            else:
                body = {"items": [{"user_id": item["user_id"], "source": item["source"],
                                   "doc_id": doc.get("doc_id") or item["doc_id"],
                                   "content_hash": doc.get("content_hash") or item["content_hash"],
                                   "chunks": [{"chunk_index": c["index"], "page_start": g[0], "page_end": g[1]}
                                              for c, g in found]}]}
                res = await _rag(rag, "PATCH", "/v1/documents/pages", json=body)
                totals["written"] += 1
                totals["chunks"] += res.get("updated_chunks", 0)
                log.info(line + f" — scritti {res.get('updated_chunks', 0)} chunk")
            done = totals["docs"]
            if done % 25 == 0:
                rate = (time.time() - t0) / done
                left = (min(args.limit, len(items)) if args.limit else len(items)) - n
                log.info(f"avanzamento: {done} documenti, ~{rate:.1f}s l'uno, ~{left * rate / 60:.0f} min rimasti")
            if args.sleep:
                await asyncio.sleep(args.sleep)
    log.info("SOMMARIO " + json.dumps(totals) + (" (dry-run: nessuna scrittura)" if args.dry_run else ""))
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--source", nargs="+", choices=SOURCES, default=list(SOURCES))
    p.add_argument("--doc-id", nargs="+", help="solo questi doc_id")
    p.add_argument("--dry-run", action="store_true", help="calcola e mostra, non scrive niente")
    p.add_argument("--limit", type=int, default=0, help="al massimo N documenti lavorati (0 = tutti)")
    p.add_argument("--sleep", type=float, default=1.0, help="pausa fra un documento e l'altro (s)")
    p.add_argument("--max-mb", type=int, default=60, help="PDF piu' grandi vengono saltati")
    p.add_argument("--min-coverage", type=float, default=0.6,
                   help="sotto questa quota di chunk ritrovati il documento non viene scritto")
    p.add_argument("--ocr", action="store_true", help="rifai l'OCR dei PDF senza testo (lento)")
    p.add_argument("--state", default=os.getenv("BACKFILL_PAGES_STATE", "/tmp/backfill-pages.json"),
                   help="documenti gia' provati senza esito")
    args = p.parse_args(argv)
    return asyncio.run(run(args))


if __name__ == "__main__":
    sys.exit(main())
