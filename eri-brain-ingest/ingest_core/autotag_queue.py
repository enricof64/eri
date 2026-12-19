# SPDX-License-Identifier: MPL-2.0
"""Documents waiting for their tags, and the pass that tags them after they were indexed.

Why a queue: tagging is one LLM call per document. On the enqueue path it made the nightly cycle wait for the
model (60 s per document when the model was down), and a failed call left the document without tags for good,
because an unchanged document is never enqueued again. Here a document that got no tags is remembered by its
identity, and a later pass asks the model again and writes the tags on the chunks already indexed, through a
RAG route that changes metadata only (no re-embedding, no new job).

What is stored: (user, source, doc_id, content_hash), the title and a retry counter. Never the text: the excerpt
is read back from the Markdown mirror, which already holds it, so there is no second copy of a document at rest.

The RAG route (`AUTOTAG_TAGS_ROUTE`, default `PATCH /v1/documents/tags`) is owned by eri-rag-api. Contract this
client expects (one batch per call, results aligned with the items):

    request  {"items": [{"user_id", "source", "doc_id", "content_hash", "tags": [...], "category": "..."}]}
    response {"results": [{"matched": <chunks of that doc_id AND content_hash>, "updated": <chunks rewritten>}]}

`content_hash` is a guard: tags computed from one version never land on a newer one. `matched` 0 means the job
is not embedded yet (or the document changed): the item stays and is retried. 404/405 = the route does not exist
on this rag-api yet: the pass stops and keeps everything.
"""

import json
import logging
import os
import time

import httpx

from ingest_core import autotag
from ingest_core.config import _REST_H, MARKDOWN_DIR, RAG_API
from ingest_core.files import md_find_path
from ingest_core.private import makedirs_private, open_private
from ingest_core.text import scrub_json, scrub_text

log = logging.getLogger("ingest")

AUTOTAG_TAGS_ROUTE = os.getenv("AUTOTAG_TAGS_ROUTE", "/v1/documents/tags").strip()
AUTOTAG_PENDING_MAX = int(os.getenv("AUTOTAG_PENDING_MAX", "5000") or 5000)
# A document whose tags could not be written after this many passes is dropped (logged): it was most likely
# deleted or replaced, and a newer version, if any, is queued under its own hash.
AUTOTAG_MAX_ATTEMPTS = int(os.getenv("AUTOTAG_MAX_ATTEMPTS", "6") or 6)
# Wall-clock budget of one pass (seconds); what is left over waits for the next one.
AUTOTAG_DRAIN_BUDGET_S = float(os.getenv("AUTOTAG_DRAIN_BUDGET_S", "600") or 600)
_BATCH = 25


def pending_file() -> str:
    return os.path.join(MARKDOWN_DIR, ".autotag-pending.json")


def _key(user: str, source: str, doc_id: str) -> str:
    return "\x1f".join((user, source, doc_id))


def load_pending() -> dict:
    try:
        with open(pending_file(), encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except FileNotFoundError:
        return {}
    except Exception as e:  # noqa: BLE001 - a corrupt queue costs some tags, never the ingest
        log.warning(f"autotag queue unreadable ({type(e).__name__}): starting empty")
        return {}


def save_pending(items: dict) -> None:
    try:
        makedirs_private(MARKDOWN_DIR, MARKDOWN_DIR)
        tmp = pending_file() + ".tmp"
        with open_private(tmp, "w", encoding="utf-8") as f:
            json.dump(items, f)
        os.replace(tmp, pending_file())
    except Exception as e:  # noqa: BLE001
        log.warning(f"autotag queue not saved: {type(e).__name__} {e}")


def add(user: str, source: str, doc_id: str, content_hash: str, title: str) -> None:
    """Remember one indexed document that still needs its tags. A newer version replaces the older entry."""
    if not (user and source and doc_id and content_hash):
        return
    items = load_pending()
    items[_key(user, source, doc_id)] = {"user_id": user, "source": source, "doc_id": doc_id,
                                         "content_hash": content_hash, "title": (title or "")[:200],
                                         "attempts": 0, "queued_at": time.time()}
    if len(items) > AUTOTAG_PENDING_MAX:
        for k in sorted(items, key=lambda k: items[k].get("queued_at", 0))[:len(items) - AUTOTAG_PENDING_MAX]:
            items.pop(k, None)
    save_pending(items)


def mirror_excerpt(source: str, doc_id: str, user: str, limit: int = 4000) -> str:
    """The first characters of the document as the Markdown mirror holds it (front matter removed). Reads only the
    head of the file: a 10 MB book costs a few KB here."""
    path = md_find_path(source, doc_id, user)
    if not path:
        return ""
    try:
        with open(path, encoding="utf-8", errors="ignore") as f:
            head = f.read(limit + 2000)
    except OSError:
        return ""
    if head.startswith("---\n"):
        end = head.find("\n---\n", 4)
        if end >= 0:
            head = head[end + 5:]
    return head[:limit]


async def _apply(batch: list) -> list | None:
    """PATCH one batch; the per-item `matched` counts, or None when the route is not there (stop the pass)."""
    async with httpx.AsyncClient(timeout=30, headers=_REST_H) as c:
        r = await c.patch(f"{RAG_API}{AUTOTAG_TAGS_ROUTE}", json={"items": batch})
    if r.status_code in (404, 405):
        return None
    r.raise_for_status()
    results = (r.json() or {}).get("results")
    if not isinstance(results, list) or len(results) != len(batch):
        raise RuntimeError("tags route answered without one result per item")
    return [int((x or {}).get("matched", 0) or 0) for x in results]


async def drain(budget_s: float = 0) -> dict:
    """Tag the pending documents and write their tags on the indexed chunks. Returns counters for the log."""
    stats = {"pending": 0, "tagged": 0, "applied": 0, "retry": 0, "dropped": 0, "route": "ok"}
    items = load_pending()
    stats["pending"] = len(items)
    if not items or not autotag.AUTOTAG_ENABLED:
        return stats
    deadline = time.monotonic() + (budget_s or AUTOTAG_DRAIN_BUDGET_S)
    breaker = autotag.Breaker()
    ready: list = []          # (key, route item)

    async def flush() -> bool:
        if not ready:
            return True
        try:
            matched = await _apply([it for _k, it in ready])
        except Exception as e:  # noqa: BLE001 - rag-api down: keep everything for the next pass
            log.warning(f"autotag queue: tags not written ({type(e).__name__} {e})".rstrip())
            for k, _it in ready:
                items[k]["attempts"] = items[k].get("attempts", 0) + 1
            stats["retry"] += len(ready)
            ready.clear()
            return True
        if matched is None:
            stats["route"] = "missing"
            log.info(f"autotag queue: {AUTOTAG_TAGS_ROUTE} not available on eri-rag-api yet, "
                     f"{len(items)} documents kept for a later pass")
            ready.clear()
            return False
        for (k, _it), n in zip(ready, matched):
            if n > 0:
                items.pop(k, None)
                stats["applied"] += 1
            else:
                items[k]["attempts"] = items[k].get("attempts", 0) + 1
                stats["retry"] += 1
        ready.clear()
        return True

    for k in sorted(items, key=lambda k: items[k].get("queued_at", 0)):
        it = items[k]
        if it.get("attempts", 0) >= AUTOTAG_MAX_ATTEMPTS:
            items.pop(k, None)
            stats["dropped"] += 1
            continue
        if breaker.open or time.monotonic() >= deadline:
            break
        text = mirror_excerpt(it["source"], it["doc_id"], it["user_id"])
        if not text.strip():
            # no mirror any more: the document was deleted or moved to another owner
            items.pop(k, None)
            stats["dropped"] += 1
            continue
        res = await autotag.tag_document(text, it.get("title", ""), breaker=breaker)
        if getattr(res, "retry", False):
            it["attempts"] = it.get("attempts", 0) + 1
            stats["retry"] += 1
            continue
        tags, category = res
        stats["tagged"] += 1
        if not tags and not category:
            items.pop(k, None)          # the model looked and found nothing to say: done
            continue
        # same sanitising as the enqueue path: a model can return anything, and it lands in the same jsonb
        ready.append((k, {"user_id": it["user_id"], "source": it["source"], "doc_id": it["doc_id"],
                          "content_hash": it["content_hash"], "tags": scrub_json(list(tags)),
                          "category": scrub_text(category or "")}))
        if len(ready) >= _BATCH and not await flush():
            break
    if ready:
        await flush()
    save_pending(items)
    log.info("autotag queue: " + ", ".join(f"{k}={v}" for k, v in stats.items()) + f", left={len(items)}")
    return stats
