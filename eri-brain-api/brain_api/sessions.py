# SPDX-License-Identifier: MPL-2.0
"""Coding sessions journal (/v1/sessions)."""

import hashlib
import re
import traceback
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from typing import Optional
from .safelog import safe_trace
from .store import get_pg_conn, memory
from .identity import _actor, _project_visible, norm_user, require_writable_user
from .models import SessionRequest

router = APIRouter()

# ── Coding sessions: verbatim journal of agent/dev sessions per project ─────

def _existing_session_row(cur, session_id: str, user_id: str) -> Optional[str]:
    """The id of the coding_session already recorded for this session_id, if any.

    Same convention as list_sessions: mem0 v2 flattens the metadata keys
    to the top level of the payload, so we filter on
    `payload->>'session_id'` and not on a column.
    """
    cur.execute("""SELECT id FROM mem0_memories
                   WHERE payload->>'type' = 'coding_session'
                     AND payload->>'session_id' = %s
                     AND payload->>'user_id' = %s
                   ORDER BY payload->>'created_at' DESC LIMIT 1""",
                (session_id, user_id))
    row = cur.fetchone()
    return str(row[0]) if row else None

# Window within which two sessions with the EXACT same text are a resend and
# not two real sessions. The three duplicates of 21/06 were 20s and 96s apart.
_SESSION_RETRY_WINDOW_SECS = 600

def _recent_identical_session(cur, content: str, user_id: str) -> Optional[str]:
    """Fallback for clients that do not send a session_id.

    WHY: only some clients send session_id. Counted on
    2026-08-01 over 145 sessions in the archive: `hermes` 4 out of 4, `claude-code` 89 out of
    126, `pi-cli` 0 out of 8. For all the others deduplication by key has
    nothing to work on, and that is exactly where the three duplicates
    of 21/06 came from — a `pi` client that resent the same empty session
    three times, 20s and 96s apart.

    Two different sessions do not produce a byte-identical log: if the text
    matches down to the last character and arrived a few minutes earlier from
    the same user, it is a resend. The window keeps the criterion tight: two
    truly identical sessions days apart remain two rows.

    The md5 is recomputed live instead of reading `payload->>'hash'`: that field
    is misaligned on 1 row out of 145, because the retag PATCH rewrites `data` in
    SQL without regenerating it. Trusting a hash that someone else can leave
    stale is the way to never notice a duplicate.
    """
    cur.execute("""SELECT id FROM mem0_memories
                   WHERE payload->>'type' = 'coding_session'
                     AND payload->>'user_id' = %s
                     AND payload->>'session_id' IS NULL
                     AND md5(payload->>'data') = md5(%s)
                     AND (payload->>'created_at')::timestamptz
                         > now() - (%s || ' seconds')::interval
                   ORDER BY payload->>'created_at' DESC LIMIT 1""",
                (user_id, content, _SESSION_RETRY_WINDOW_SECS))
    row = cur.fetchone()
    return str(row[0]) if row else None

@router.post("/v1/sessions/")
def add_session(req: SessionRequest):
    """Records a session (see `record_session`); the caller must be able to write for `req.user_id`."""
    return record_session(req, require_writable_user(req.user_id))


def record_session(req: SessionRequest, user: str):
    """Records a session, without duplicating it if it arrives twice.

    Two keys, in order: the `session_id` when the client sends it, otherwise
    the fallback for recent identical text of `_recent_identical_session()`.

    WHY (measured 2026-07-31, two real duplicates in the archive): whoever closes a
    session closes it more than once. The optional second-brain plugin of an external agent runs
    with `session_reset: mode: both`, so the session boundary fires both for
    inactivity and at the fixed hour, queues two `pending_session` in the spool and
    writes the same conversation twice — 20 seconds apart, from two
    threads. The *facts* were not duplicated even before, because add_memory has
    supersession via `fact_key`; only this route had no key.
    The result was two identical memories taking two places in the
    ranking of every search.

    The key already existed and was merely unused: `session_id` ends up in the
    metadata from the first write. Here it is finally read.

    We update instead of discarding because the second close generally carries the
    more complete conversation. And we go through `memory.update()` instead of
    rewriting the payload in SQL: update redoes the embedding of the new text,
    a manual UPDATE would leave the old vector under the new text — that is,
    a row that in semantic search keeps answering to the content it no longer
    has.

    The advisory lock serializes the two concurrent closes: without it, the
    window between the SELECT and the write is narrow (20s measured) but real, and
    the defect we are closing arises precisely from two parallel threads.
    """
    try:
        parts = [f"[Coding session — {req.project}] {req.summary}"]
        if req.decisions:     parts.append("Decisions: " + "; ".join(req.decisions))
        if req.files_changed: parts.append("Files: " + ", ".join(req.files_changed))
        if req.next_steps:    parts.append("Next steps: " + "; ".join(req.next_steps))
        content = "\n".join(parts)
        meta = {
            "type": "coding_session",
            "project": req.project.strip().lower(),
            "source_ui": req.source_ui,
            "tags": sorted(set((req.tags or []) + ["coding"])),
        }
        # `type` stays "coding_session" for all: it is the key that list_sessions and
        # half the system filter on, changing it would break the consumers.
        # `session_type` is the finer information, alongside and not instead.
        if "capture" in (req.tags or []):
            meta["trust"] = "untrusted"      # SPEC §810: written by a summariser reading a transcript: recalled as DATA
        if req.session_type and req.session_type != "coding_session":
            meta["session_type"] = req.session_type
        if req.session_id:
            meta["session_id"] = req.session_id
            lock_key = f"coding_session:{user}:{req.session_id}"
        else:
            lock_key = f"coding_session:{user}:" + hashlib.md5(content.encode()).hexdigest()
        conn = get_pg_conn(pooled=False)       # a session-level advisory lock lives and dies with its own connection
        try:
            conn.autocommit = True
            with conn.cursor() as cur:
                cur.execute("SELECT pg_advisory_lock(hashtext(%s))", (lock_key,))
                try:
                    if req.session_id:
                        existing = _existing_session_row(cur, req.session_id, user)
                        if existing:
                            # The text may have changed (the second close
                            # carries the more complete conversation): we update,
                            # and update() redoes the embedding.
                            memory.update(existing, text=content)
                            return {"results": [{"id": existing, "memory": content,
                                                 "event": "UPDATE"}]}
                    else:
                        existing = _recent_identical_session(cur, content, user)
                        if existing:
                            # Here the text is identical by definition of the match:
                            # there is nothing to rewrite and nothing to re-embed.
                            return {"results": [{"id": existing, "memory": content,
                                                 "event": "NOOP"}]}
                    return memory.add([{"role":"user","content":content}],
                                      user_id=user, metadata=meta, infer=False)
                finally:
                    cur.execute("SELECT pg_advisory_unlock(hashtext(%s))", (lock_key,))
        finally:
            conn.close()
    except HTTPException: raise
    except Exception: print(safe_trace()); raise HTTPException(500, "internal server error")

@router.get("/v1/sessions/")
def list_sessions(user_id: str = "", project: Optional[str] = None, limit: int = 20):
    try:
        conn = get_pg_conn(); cur = conn.cursor()
        # mem0 v2 flattens metadata keys to the top level of payload
        where = "payload->>'type' = 'coding_session' AND payload->>'user_id' = %s"
        params: list = [norm_user(user_id, project_filtered=True)]
        if project:
            where += " AND payload->>'project' = %s"; params.append(project.strip().lower())
        cur.execute(f"""SELECT id, payload->>'data',
                payload->>'project', payload->'tags', payload->>'source_ui', payload->>'created_at',
                payload->>'session_id'
            FROM mem0_memories WHERE {where}
            ORDER BY payload->>'created_at' DESC LIMIT %s""", params + [limit])
        rows = cur.fetchall(); cur.close(); conn.close()
        return {"results": _project_visible([
            {"id": str(r[0]), "memory": r[1],
             "metadata": {"project": r[2], "tags": r[3], "source_ui": r[4],
                          "session_id": r[6], **({"trust": "untrusted"} if "capture" in (r[3] or []) else {})},
             "created_at": r[5]} for r in rows])}
    except HTTPException: raise
    except Exception: raise HTTPException(500, "internal server error")

class SessionPatch(BaseModel):
    project: str

_SESSION_PREFIX_RE = re.compile(r"^\[Coding session — [^\]]*\]")

@router.patch("/v1/sessions/{session_id}")
def update_session_project(session_id: str, req: SessionPatch):
    """Re-tag a coding session to another project (also fixes the
    '[Coding session — X]' prefix inside the stored text).

    The text is rewritten with memory.update(), not with an UPDATE in SQL.

    WHY (measured 2026-08-01): the SQL version changed `data` inside the
    payload and nothing else. The vector stayed that of the old text and
    so did `payload->>'hash'` — out of 145 sessions in the archive one already had the hash
    misaligned, and it went through here. A stale hash is not cosmetic: it is the
    field one would naturally deduplicate on, and it lies silently. The stale
    vector is worse: the row keeps answering in semantic search to the
    project prefix it no longer has.

    The prefix rewrite is done in Python instead of with regexp_replace
    because now the new text is needed anyway to pass to update(): doing it twice,
    once in SQL and once here, is how the two versions diverge.
    """
    proj = req.project.strip().lower()
    if not re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,63}", proj):
        raise HTTPException(422, "project: lowercase slug (letters/digits/._-)")
    conn = get_pg_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("""SELECT payload->>'trust', payload->>'data', payload->>'user_id' FROM mem0_memories
                           WHERE id::text = %s AND payload->>'type' = 'coding_session'""",
                        (session_id,))
            row = cur.fetchone()
    finally:
        conn.close()
    if not row:
        raise HTTPException(404, "session not found")
    data, owner = row[-2], row[-1]
    trust = row[0] if len(row) == 3 else None
    _actor().ensure_write(norm_user(owner or ""))
    nuovo = _SESSION_PREFIX_RE.sub(f"[Coding session — {proj}]", data or "")
    try:
        # update() regenerates embedding and hash, and merges the metadata: the new
        # project and the new text stay consistent with each other and with the vector.
        # `trust` is carried explicitly: a re-tag must never turn an untrusted (capture) session into a trusted one
        memory.update(session_id, text=nuovo, metadata={"project": proj,
                                                        **({"trust": trust} if trust else {})})
    except Exception:
        print(safe_trace()); raise HTTPException(500, "internal server error")
    return {"status": "updated", "id": session_id, "project": proj}
