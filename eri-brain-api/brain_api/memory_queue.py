# SPDX-License-Identifier: MPL-2.0
"""The retry queue of our own extraction (`MEMORY_EXTRACT=ours`): a failed `infer=true` request is parked, then retried.

    request  POST /v1/memories infer=true  -> extraction fails -> reported as `extraction_error` (as before) AND parked
    drain    POST /v1/internal/memory-extract-queue/drain   (service credential; the ingest scheduler calls it every
             MEMORY_QUEUE_DRAIN_MIN minutes, no LLM work happens in the ingest process)

Without this, a model that is down for an hour silently loses what people told ERI in that hour (the caller got an
`extraction_error` and may not retry). With it nothing is lost, and there is no new long-running container.

Privacy: the queue holds the person's MESSAGES, so it is short-lived. A row goes when the extraction succeeds, after
MAX_ATTEMPTS, or after TTL_DAYS; at most MAX_PER_USER rows wait per person; `last_error` is an exception type, never a text.
Erase and export list the table (`memory_extract_queue`, migration 0032)."""
from __future__ import annotations

import hashlib
import json
import logging
import os
import time
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends

from .identity import require_service
from .store import get_pg_conn

log = logging.getLogger("brain_api.memqueue")
router = APIRouter()

MAX_ATTEMPTS = 5
TTL_DAYS = 7
MAX_PER_USER = 200
LEASE_MIN = 15          # a claimed row is not offered again for this long (a crashed drain does not retry it in a loop)
DEFAULT_BATCH = 10
WALL_SECONDS = 150


def enabled() -> bool:
    return (os.getenv("MEMORY_EXTRACT") or "mem0").strip().lower() == "ours" \
        and (os.getenv("MEMORY_EXTRACT_QUEUE") or "on").strip().lower() not in ("0", "off", "false", "no")


def _hash(messages: Any) -> str:
    return hashlib.sha256(json.dumps(messages, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()


def enqueue(user_id: str, messages: Any, metadata: Optional[Dict[str, Any]], error: str) -> bool:
    """Park a failed extraction. Best effort: the request already answered, a queue problem must not turn it into a 500."""
    if not enabled() or not user_id or not messages:
        return False
    # only the exception type: `error` is "LLM extraction failed (TimeoutError): content not logged" or "... not parseable ..."
    kind = (error or "")[:80]
    try:
        conn = get_pg_conn()
        try:
            with conn, conn.cursor() as cur:
                cur.execute("SELECT count(*) FROM memory_extract_queue WHERE user_id = %s", (user_id,))
                if cur.fetchone()[0] >= MAX_PER_USER:
                    return False
                cur.execute("INSERT INTO memory_extract_queue (user_id, messages_hash, messages, metadata, last_error, next_attempt_at) "
                            "VALUES (%s, %s, %s::jsonb, %s::jsonb, %s, now() + interval '2 minutes') "
                            "ON CONFLICT (user_id, messages_hash) DO NOTHING",
                            (user_id, _hash(messages), json.dumps(messages, default=str), json.dumps(metadata or {}, default=str), kind))
                return True
        finally:
            conn.close()
    except Exception as e:  # noqa: BLE001
        log.warning("memory queue: enqueue failed (%s)", type(e).__name__)
        return False


def _purge(cur) -> int:
    cur.execute("DELETE FROM memory_extract_queue WHERE created_at < now() - make_interval(days => %s) "
                "OR (attempts >= %s AND next_attempt_at < now())", (TTL_DAYS, MAX_ATTEMPTS))
    return cur.rowcount


def _claim() -> Optional[Dict[str, Any]]:
    conn = get_pg_conn()
    try:
        with conn, conn.cursor() as cur:
            cur.execute("UPDATE memory_extract_queue SET attempts = attempts + 1, next_attempt_at = now() + make_interval(mins => %s) "
                        "WHERE id = (SELECT id FROM memory_extract_queue WHERE next_attempt_at <= now() AND attempts < %s "
                        "ORDER BY id FOR UPDATE SKIP LOCKED LIMIT 1) "
                        "RETURNING id, user_id, messages, metadata, attempts, created_at", (LEASE_MIN, MAX_ATTEMPTS))
            r = cur.fetchone()
            return {"id": r[0], "user_id": r[1], "messages": r[2], "metadata": r[3] or {}, "attempts": r[4],
                                                                                  "created_at": r[5]} if r else None
    finally:
        conn.close()


def _finish(row_id: int, error: Optional[str], attempts: int) -> None:
    conn = get_pg_conn()
    try:
        with conn, conn.cursor() as cur:
            if error is None:
                cur.execute("DELETE FROM memory_extract_queue WHERE id = %s", (row_id,))
            else:
                backoff = min(120, 5 * 2 ** attempts)       # minutes: 10, 20, 40, 80, 120
                cur.execute("UPDATE memory_extract_queue SET last_error = %s, next_attempt_at = now() + make_interval(mins => %s) "
                            "WHERE id = %s", (error[:80], backoff, row_id))
    finally:
        conn.close()


def _run_one(row: Dict[str, Any]) -> Optional[str]:
    """One parked extraction, through the same stand-in the route uses. None = done, else the error."""
    from . import store
    store._extract_reset()
    meta = dict(row["metadata"] or {})
    when = row.get("created_at")
    if when and not meta.get("created_at"):
        # "yesterday" means the day before the person SAID it, not before this retry: the original time is the observation date
        meta["created_at"] = when.isoformat() if hasattr(when, "isoformat") else str(when)
    res = store.memory.add(row["messages"], user_id=row["user_id"], metadata=meta, infer=True)
    err = store._extract_error()
    if err and not (res or {}).get("results"):
        return err
    fk = str(meta.get("fact_key") or "").strip().lower()
    if fk:                                                  # the route's own follow-up, for a single-valued fact
        from .memories import _supersede_by_fact_key
        _supersede_by_fact_key(row["user_id"], fk)
    return None


def drain(max_items: int = DEFAULT_BATCH, wall_seconds: float = WALL_SECONDS) -> Dict[str, int]:
    out = {"purged": 0, "done": 0, "failed": 0}
    conn = get_pg_conn()
    try:
        with conn, conn.cursor() as cur:
            out["purged"] = _purge(cur)
    finally:
        conn.close()
    t0 = time.monotonic()
    while sum(out[k] for k in ("done", "failed")) < max_items and time.monotonic() - t0 < wall_seconds:
        row = _claim()
        if row is None:
            break
        try:
            err = _run_one(row)
        except Exception as e:  # noqa: BLE001
            err = f"{type(e).__name__}"
        _finish(row["id"], err, row["attempts"])
        out["failed" if err else "done"] += 1
    return out


@router.post("/v1/internal/memory-extract-queue/drain")
def drain_route(max_items: int = DEFAULT_BATCH, act=Depends(require_service)):
    """Retry the parked extractions (service credential: the ingest scheduler). A no-op unless MEMORY_EXTRACT=ours."""
    if not enabled():
        return {"skipped": "MEMORY_EXTRACT is not ours"}
    return drain(max(1, min(int(max_items), 50)))
