# SPDX-License-Identifier: MPL-2.0
"""Client of the RAG API: splitting, the ingest queue and its worker, known-document lookups and deletions."""

import asyncio
import logging
import os
from urllib.parse import quote

import httpx

import pages as page_map
from ingest_core import autotag as _autotag
from ingest_core import autotag_queue
from ingest_core.autotag import auto_tag
from ingest_core.config import (
    _REST_H,
    INGEST_USER,
    ERI_BRAIN_API_URL,
    MIN_DOC_CHARS,
    RAG_API,
    RAG_PART_MAX_CHARS,
    RAG_PIPELINE_VERSION,
)
from ingest_core import outcome
from ingest_core import parity
from ingest_core.files import delete_markdown
from ingest_core.scopes import all_users
from ingest_core.text import _iso_day, scrub_json, scrub_text

log = logging.getLogger("ingest")

# ── Core async helpers ─────────────────────────────────────────────────────

async def _rag_post(path: str, **kwargs) -> httpx.Response:
    async with httpx.AsyncClient(timeout=180, headers=_REST_H) as c:
        r = await c.post(f"{RAG_API}{path}", **kwargs)
        r.raise_for_status()
        return r

# Documents the current pass did NOT manage to enqueue, with the reason.
# It lives for the duration of a single source: `_run_source` clears it before
# launching the source and reads it right after, to publish a status that is visible.
_enqueue_failures: list[tuple[str, str]] = []

# Sources the current cycle completed while leaving some documents behind.
_degraded_sources: list[str] = []

def _enqueue_failure_summary() -> str:
    if not _enqueue_failures:
        return ""
    head = "; ".join(f"{doc_id}: {reason}" for doc_id, reason in _enqueue_failures[:3])
    extra = f" (+{len(_enqueue_failures) - 3} altri)" if len(_enqueue_failures) > 3 else ""
    return f"{len(_enqueue_failures)} documenti non accodati — {head}{extra}"[:500]

def split_for_ingest(text: str, limit: int = 0) -> list[str]:
    return [text[a:b] for a, b in split_spans(text, limit)]

def split_spans(text: str, limit: int = 0) -> list[tuple[int, int]]:
    """Split a text that is too long for a single ingest request.

    The cut looks for a paragraph boundary, then a line boundary, then a
    sentence boundary, and only as a last resort cuts mid-word: a book cut in
    the middle of a sentence yields two meaningless edge chunks, and those end
    up in the embeddings like any other.

    No overlap between parts: the 100-character overlap is already added by
    eri-rag-api's chunker inside each part, and replicating it here would
    duplicate indexed text. Only one seam per part is lost.
    """
    limit = limit or RAG_PART_MAX_CHARS
    if len(text) <= limit:
        return [(0, len(text))]
    parts, start, n = [], 0, len(text)
    while start < n:
        end = min(start + limit, n)
        if end < n:
            window = text[start:end]
            cut = window.rfind("\n\n")
            if cut < limit // 2:
                cut = window.rfind("\n")
            if cut < limit // 2:
                cut = max(window.rfind(". "), window.rfind("! "), window.rfind("? "))
            if cut >= limit // 2:
                end = start + cut + 1
        parts.append((start, end))
        start = end
    return [(a, b) for a, b in parts if text[a:b].strip()]

async def rag_ingest(text: str, source: str, title: str,
                     doc_id: str = "", file_type: str = "text",
                     content_hash: str = "", user: str = "", ocr_metadata: dict | None = None,
                     doc_date: str = "", meta: dict | None = None,
                     pages: list | None = None) -> bool:
    """Persist work first; the queue worker performs the expensive embedding.

    `doc_date` (SPEC §119) is the document's OWN date, as the source knows
    it — not the ingest timestamp. It is normalised to YYYY-MM-DD here with
    `_iso_day`, so a caller can pass through whatever the source gave it
    (an ISO date-time, an already-short date, garbage) without risking a 422
    from eri-rag-api: anything `_iso_day` cannot make sense of is dropped,
    never invented. `meta` (correspondent/document_type) is scrubbed the same
    way as tags/category — an LLM or an upstream API can return anything, and
    it all lands in the same jsonb payload.

    `pages` (SPEC §156): the PDF's [(number, text), …]. Each part then carries
    `page_starts` ([[offset in the part, page], …]) and eri-rag-api stores
    `page_start`/`page_end` on every chunk. It changes neither the text nor the
    content_hash: an unchanged document is not re-embedded for it."""
    # Single choke point: every connector enqueues from here, so sanitising
    # here covers all of them. Fixing Nextcloud alone would have left the trap
    # armed for Paperless, AFFiNE, HiNotes, email attachments and archives —
    # sources that extract text from the same file types.
    where = f"{source}/{doc_id or title}"
    text = scrub_text(text, where).strip()
    title = scrub_text(title)
    doc_id = scrub_text(doc_id)
    if ocr_metadata:
        ocr_metadata = scrub_json(ocr_metadata)
    if not text or len(text) < MIN_DOC_CHARS:
        # The rejection used to be SILENT: `False` here is indistinguishable from
        # "already up to date" for every caller, which only uses it to count. A
        # log line is the difference between a missing document and a missing
        # document whose reason is known.
        log.debug(f"skip {where}: {len(text)} caratteri < {MIN_DOC_CHARS}")
        return False
    # Tags are metadata: they are in neither the job key nor the embedding header (eri-rag-api `_job_key`,
    # `embed_header`), so a document enqueued without them and tagged later is the same job, the same vectors.
    if _autotag.AUTOTAG_ASYNC:
        tags, category, tag_later = [], "", _autotag.AUTOTAG_ENABLED
    else:
        tagged = await auto_tag(text, title)
        tags, category = tagged
        tag_later = bool(getattr(tagged, "retry", False))
    priority = 20 if source in {"calendar", "digest", "monica", "pim", "wearables"} else (200 if file_type in {"mp4", "mov", "mkv", "avi", "audio", "video"} else 100)
    payload = {"text": text, "source": source, "title": title, "doc_id": doc_id,
               "file_type": file_type, "user_id": user or INGEST_USER,
               "content_hash": content_hash, "pipeline_version": RAG_PIPELINE_VERSION,
               "priority": priority}
    # tags and category come from an LLM: they go through the same sanitising, since
    # a model can return anything and it ends up in the same jsonb.
    if tags: payload["tags"] = scrub_json(tags)
    if category: payload["category"] = scrub_text(category)
    if ocr_metadata: payload["ocr_metadata"] = ocr_metadata
    day = _iso_day(doc_date)
    if day: payload["doc_date"] = day
    if meta:
        # Same whitelist as eri-rag-api's `normalize_meta`: only these two
        # keys, only non-empty strings. Filtering here too means a stray
        # field from an upstream API never even leaves this process.
        scrubbed = scrub_json(meta)
        clean_meta = {k: scrub_text(str(scrubbed[k])) for k in ("correspondent", "document_type")
                     if isinstance(scrubbed.get(k), str) and scrubbed[k].strip()}
        if clean_meta: payload["meta"] = clean_meta

    # A university textbook does not fit in a single request: eri-rag-api's model
    # stops at 2M characters and used to answer 422 `string_too_long`, i.e. the
    # whole document was rejected and the pass carried on: entire books vanished
    # from Nextcloud this way, all silently.
    # The parts keep the same doc_id (see the comment in IngestRequest on the RAG
    # side): a suffix in the doc_id would have made the stale-document sweeper
    # delete parts 2..N on the next pass.
    starts: list = []
    if pages:
        try:
            starts = page_map.page_starts(text, [(int(n), scrub_text(str(t or ""))) for n, t in pages])
        except Exception as e:  # pages are a bonus: never lose the document for them
            log.warning(f"pages: '{where}' non mappate ({e})")
    spans = split_spans(text)
    parts = [text[a:b] for a, b in spans]
    if len(parts) > 1:
        log.info(f"RAG: '{title}' e' lungo {len(text)} caratteri → {len(parts)} parti "
                 f"(tetto {RAG_PART_MAX_CHARS})")
    queued = False
    for i, part_text in enumerate(parts):
        part_payload = dict(payload, text=part_text, part_index=i, part_total=len(parts))
        if starts:
            ps = page_map.slice_starts(starts, *spans[i])
            if ps:
                part_payload["page_starts"] = ps
        created = await _enqueue_rag_part(part_payload, source, doc_id, title, user, i, len(parts))
        if created:
            queued = True
        parity.decision("enqueue", source=source, doc_id=doc_id, user=user or INGEST_USER,
                        content_hash=content_hash, pipeline_version=RAG_PIPELINE_VERSION, part_index=i,
                        part_total=len(parts), created=bool(created))
    if queued and tag_later:
        # Only documents that created work: an already indexed version keeps the tags it has.
        autotag_queue.add(user or INGEST_USER, source, doc_id, content_hash, title)
    return queued

async def _enqueue_rag_part(payload: dict, source: str, doc_id: str, title: str,
                            user: str, part_index: int, part_total: int) -> bool:
    """Enqueue one part. Returns True if it created new work."""
    part = f" [parte {part_index + 1}/{part_total}]" if part_total > 1 else ""
    for attempt, delay in enumerate((2, 8, 30), start=1):
        try:
            result = (await _rag_post("/v1/jobs/ingest", json=payload)).json()
            # A completed identical job needs no new work; queued/running work is durable.
            if result.get("status") == "succeeded" and part_index == 0:
                # `already_indexed` = the rows are there. `succeeded` = this exact job ran once, yet no row exists
                # (rag-api checks the rows first): the document is NOT in the index, and only a rag-api that
                # re-queues such jobs (#65) indexes it again. Until then: visible, not silent.
                outcome.note_stale_success(source, doc_id or title)
            return result.get("status") not in {"succeeded", "already_indexed"}
        except httpx.HTTPStatusError as e:
            # A 4xx is deterministic: retrying it three times with 40 s of waits
            # will not make it pass, it only delays the sources that come after.
            # And the response body must be logged: `raise_for_status` throws it
            # away, and that is where FastAPI writes WHICH field was rejected.
            # Without it a 422 only says "Unprocessable Entity" — the reason it
            # took half a day to work out that the problem was the character count.
            if 400 <= e.response.status_code < 500 and e.response.status_code != 429:
                detail = " ".join(e.response.text.split())[:300]
                log.error(f"RAG queue enqueue RIFIUTATO source={source} doc_id='{doc_id}' "
                          f"title='{title}'{part} user={user or INGEST_USER}: "
                          f"HTTP {e.response.status_code} {detail}")
                _enqueue_failures.append((doc_id or title,
                                          f"HTTP {e.response.status_code} {detail}"[:200]))
                return False
            if attempt == 3:
                log.error(f"RAG queue enqueue FAILED source={source} doc_id='{doc_id}' "
                          f"title='{title}'{part} user={user or INGEST_USER}: {e}")
                _enqueue_failures.append((doc_id or title, " ".join(str(e).split())[:200]))
                return False
            await asyncio.sleep(delay)
        except Exception as e:
            if attempt == 3:
                # A failed enqueue dies BEFORE the job row exists, so no `ingest_jobs`
                # counter will ever see it: if we do not record it here, the
                # document vanishes without a trace and is retried forever on every
                # cycle. `error` level (not `warning`) and the doc_id in clear
                # because this is exactly the document that will not be indexed.
                log.error(f"RAG queue enqueue FAILED source={source} doc_id='{doc_id}' title='{title}'{part} user={user or INGEST_USER}: {e}")
                # The reason goes on a single line: it ends up in `last_error`, which the
                # dashboard and /v1/today show truncated to 300 characters.
                _enqueue_failures.append((doc_id or title, " ".join(str(e).split())[:200]))
                return False
            await asyncio.sleep(delay)
    return False

async def queue_worker():
    """Single durable worker. A lease makes abandoned work retry after restart."""
    worker_id = f"ingest-{os.getenv('HOSTNAME', 'local')}-{os.getpid()}"
    while True:
        try:
            response = await _rag_post("/v1/jobs/claim", json={"worker_id": worker_id, "lease_seconds": 900})
            job = response.json().get("job")
            if not job:
                await asyncio.sleep(int(os.getenv("RAG_QUEUE_POLL_SECONDS", "15")))
                continue
            job_id, kind, payload = str(job["id"]), job.get("kind"), job.get("payload") or {}
            if kind != "rag_ingest":
                raise RuntimeError(f"unsupported queue job kind {kind}")
            try:
                r = await _rag_post("/v1/ingest", json=payload)
                await _rag_post(f"/v1/jobs/{job_id}/complete", json={"success": True})
                log.info(f"RAG queue: job {job_id[:8]} {r.json().get('status', 'done')}")
            except Exception as e:
                log.warning(f"RAG queue: job {job_id[:8]} failed: {e}")
                try:
                    await _rag_post(f"/v1/jobs/{job_id}/complete", json={"success": False, "error": str(e)[:1000]})
                except Exception as complete_error:
                    log.error(f"RAG queue: cannot record failure {job_id[:8]}: {complete_error}")
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log.warning(f"RAG queue worker error: {e}")
            await asyncio.sleep(10)

async def rag_fetch_known(source: str, only_user: str = "") -> dict:
    """Return {doc_id: {user_id: content_hash}} for one source.

    Keeping every owner prevents one user's document from masking another's
    document with the same external ID.

    `only_user` restringe la vista a un solo proprietario, ed è obbligatorio per
    i connettori per-utente: quelli girano una volta per persona e il risultato
    finisce in `stale_in_window()`, che considera obsoleto tutto ciò che è noto
    ma non è stato appena visto. Senza il filtro, il giro di un utente
    dichiarerebbe obsoleti i documenti di tutti gli altri e li cancellerebbe.
    """
    known: dict = {}
    try:
        async with httpx.AsyncClient(timeout=30, headers=_REST_H) as c:
            for uid in ([only_user] if only_user else all_users()):
                r = await c.get(f"{RAG_API}/v1/sources",
                                params={"user_id": uid, "source": source})
                r.raise_for_status()
                for item in r.json().get("sources", []):
                    known.setdefault(item["doc_id"], {})[uid] = f"{item.get('content_hash', '')}\0{item.get('pipeline_version', 'v1')}"
    except Exception as e:
        log.warning(f"rag_fetch_known failed for '{source}': {e}")
    parity.save_input(f"known-{source}-{only_user or 'all'}", known)
    return known

def is_known_unchanged(known: dict, doc_id: str, h: str, owner: str) -> bool:
    return known.get(doc_id, {}).get(owner) == f"{h}\0{RAG_PIPELINE_VERSION}"

async def purge_distilled(source: str, doc_id: str, user: str) -> int:
    """Delete the memories distilled from one document for one (former) owner.

    The RAG copy of a document that changes owner was always removed; the facts
    the weekly distiller extracted from it were not (audit 2026-10-11, finding
    26): a payslip re-routed from `family` to `alice` left its salary facts in
    `family`, readable by everyone in it. eri-brain-api deletes them on the internal
    route (service token). A failure is logged and returns None: the caller
    then keeps the previous owner's RAG copy, so the next cycle sees the owner
    change again and retries (code review 2026-10-23)."""
    if not user:
        return 0
    try:
        async with httpx.AsyncClient(timeout=30, headers=_REST_H) as c:
            r = await c.post(f"{ERI_BRAIN_API_URL}/v1/internal/distilled/purge",
                             json={"user_id": user, "source": source, "doc_id": doc_id})
            r.raise_for_status()
            n = int(r.json().get("deleted", 0))
        if n:
            log.info(f"{source}: '{doc_id}' — {n} distilled memories of {user} purged")
        return n
    except Exception as e:
        log.warning(f"purge_distilled failed for '{source}/{doc_id}' ({user}): {e}")
        return None

async def evict_if_owner_changed(known: dict, doc_id: str, owner: str, source: str,
                                 per_user_mirror: bool = False):
    """A document moved between users: remove its previous source copy AND the
    memories distilled from it for the previous owner.

    `per_user_mirror`: delete only the previous owner's Markdown mirror (for
    per-user sources where the same doc_id can legitimately exist under two
    owners, like a calendar UID)."""
    for previous_owner in list(known.get(doc_id, {})):
        if previous_owner != owner:
            # Facts first: the RAG inventory is what remembers the previous
            # owner. Removing the RAG copy before a failed purge would forget
            # it, and the distilled facts would stay with them for good.
            if await purge_distilled(source, doc_id, previous_owner) is None:
                log.error(f"{source}: '{doc_id}' moved from {previous_owner}, but its distilled "
                          f"memories could not be purged: RAG copy kept, retried next cycle")
                continue
            parity.decision("evict", source=source, doc_id=doc_id, user=previous_owner, new_owner=owner)
            await rag_delete(doc_id, source, previous_owner)
            delete_markdown(source, doc_id, user=previous_owner if per_user_mirror else "")
            log.info(f"{source}: '{doc_id}' moved {previous_owner} → {owner or 'quarantine'}, re-indexing")

async def rag_delete_known_owners(doc_id: str, source: str, known: dict) -> int:
    """Delete a stale document only from owners recorded for that source."""
    owners = (known.get(doc_id) or {}).keys()
    for owner in owners:
        parity.decision("delete", source=source, doc_id=doc_id, user=owner)
    return sum([await rag_delete(doc_id, source, owner) for owner in owners])

async def rag_delete(doc_id: str, source: str, user: str | None = None) -> int:
    """Delete only one source document; never delete an unrelated same-ID row."""
    try:
        params = {"source": source}
        if user:
            params["user_id"] = user
        async with httpx.AsyncClient(timeout=30, headers=_REST_H) as c:
            # Nextcloud ids are WebDAV hrefs (slashes, spaces, '?'): encoded whole.
            r = await c.delete(f"{RAG_API}/v1/source/{quote(doc_id, safe='')}", params=params)
            r.raise_for_status()
            return r.json().get("deleted", 0)
    except Exception as e:
        log.warning(f"rag_delete failed for '{source}/{doc_id}': {e}")
        return 0
