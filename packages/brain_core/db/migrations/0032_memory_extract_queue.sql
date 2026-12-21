-- 0032_memory_extract_queue.sql
--
-- The retry queue of our own memory extraction (MEMORY_EXTRACT=ours, docs/dev/mem0-replacement.md section 4).
-- When the model call of `POST /v1/memories` (infer=true) fails or answers something unparseable, the request still reports
-- `extraction_error` to the caller as before; the messages are also parked here and retried by the drain job.
--
-- * NEW TABLE ONLY. Idempotent (IF NOT EXISTS). Reversible: ../rollback/0032_memory_extract_queue.sql.
-- * It holds the PERSON'S MESSAGES, so it is short-lived by design: a row is deleted when the extraction succeeds, after
--   `attempts` reaches the cap, or after 7 days, whichever comes first (the drain job does the purge). It is covered by
--   erase and export (both list it).
-- * `last_error` is the exception TYPE only ("TimeoutError"), never a text.
-- * (user_id, messages_hash) is unique: the same failed request sent twice is queued once.
-- * Numbered 0032: 0028 stays the documented hole (the memory shadow migration, applied in production from the old branch).

CREATE TABLE IF NOT EXISTS memory_extract_queue (
    id               bigserial PRIMARY KEY,
    user_id          text        NOT NULL,
    messages_hash    text        NOT NULL,
    messages         jsonb       NOT NULL,
    metadata         jsonb       NOT NULL DEFAULT '{}'::jsonb,
    attempts         integer     NOT NULL DEFAULT 0,
    last_error       text,
    created_at       timestamptz NOT NULL DEFAULT now(),
    next_attempt_at  timestamptz NOT NULL DEFAULT now(),
    UNIQUE (user_id, messages_hash)
);

CREATE INDEX IF NOT EXISTS memory_extract_queue_due_idx ON memory_extract_queue (next_attempt_at);
