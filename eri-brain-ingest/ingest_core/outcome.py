# SPDX-License-Identifier: MPL-2.0
"""What went wrong inside one source run, for the status the cycle publishes.

The connectors catch their own errors (one broken account must not stop the others), log them and return. The
cycle then saw a function that returned normally and published `complete`: on 2026-12-19 Paperless (HTTP 400 on
every call), AFFiNE (not signed in) and HiNotes (HTTP 401) all ran nothing and all showed green. Every place
that swallows an error calls `failed()` instead of `log.error()`, and `_run_source` turns what was recorded into
the status:

    nothing recorded                         complete (or degraded, for documents not enqueued)
    failures, and at least one account ok    degraded   (a per-account source where some accounts worked)
    failures, nothing ok                     failed     (with the first reasons in `last_error`)

The list lives for one source: `_run_source` clears it before the run and reads it after, like `_enqueue_failures`.
"""

import logging

log = logging.getLogger("ingest")

_failures: list[str] = []
_accounts_ok: list[str] = []
# Documents rag-api says it indexed (job `succeeded`) that are NOT in the index (`/v1/sources`): the cycle
# downloads, extracts and tags them again every night. See `note_stale_success`.
_stale_success: list[str] = []


def clear() -> None:
    _failures.clear()
    _accounts_ok.clear()
    _stale_success.clear()


def failed(message: str) -> None:
    """Log an error that stopped (part of) a source, and record it for the source's status."""
    log.error(message)
    _failures.append(" ".join(str(message).split())[:300])


def account_ok(account: str = "") -> None:
    """A per-account source finished one account without recording a failure."""
    _accounts_ok.append(account)


async def per_account(label: str, account: str, coro) -> None:
    """Run one account of a per-account source: an exception is a recorded failure, a clean run counts as ok."""
    before = len(_failures)
    try:
        await coro
    except Exception as e:  # noqa: BLE001 - one broken account never stops the others
        failed(f"{label}[{account}] error: {type(e).__name__}: {e}")
    if len(_failures) == before:
        account_ok(account)


def note_stale_success(source: str, doc_id: str) -> None:
    """rag-api answered `succeeded` to an enqueue: the same job ran once, but the document has no rows in the
    index any more (an older rag-api does not re-queue it). Nothing gets indexed, and the next cycle does the
    whole download/extract/tag again. Counted and shown, never hidden."""
    if not _stale_success:
        log.warning(f"{source}: rag-api reports a document as already processed although it is not in the "
                    "index; it will be reworked every cycle until rag-api re-queues such jobs")
    _stale_success.append(doc_id)


def failures() -> list:
    return list(_failures)


def status(enqueue_failed: bool) -> str:
    if _failures:
        return "degraded" if _accounts_ok else "failed"
    return "degraded" if (enqueue_failed or _stale_success) else "complete"


def summary() -> str:
    parts = []
    if _failures:
        extra = f" (+{len(_failures) - 3} more)" if len(_failures) > 3 else ""
        parts.append("; ".join(_failures[:3]) + extra)
    if _stale_success:
        parts.append(f"{len(_stale_success)} documents marked indexed by rag-api but missing from the index "
                     "(reworked every cycle)")
    return " | ".join(parts)[:500]


def details() -> dict:
    return {"failures": len(_failures), "accounts_ok": len(_accounts_ok), "indexed_missing": len(_stale_success)}
