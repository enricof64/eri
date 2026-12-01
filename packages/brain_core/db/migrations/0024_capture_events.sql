-- 0024_capture_events.sql
--
-- Raw events of coding-session capture (SPEC §810): what a coding CLI reports
-- while a session runs, kept until the session is summarised and 30 days after.
-- NOT in mem0_memories on purpose: hundreds of small rows per session would be
-- embedded one by one and would pollute recall; only the summary becomes a
-- coding session (through the existing add_session logic).
--
-- Safe on a live database:
-- * TWO NEW TABLES, nothing altered; older images do not know them.
-- * IDEMPOTENT. IF NOT EXISTS everywhere; a second run is a no-op.
-- * NOTHING USES IT UNTIL /v1/capture/* is called; the routes answer 503
--   `capture.unavailable` while the tables are missing.
-- * REVERSIBLE. ../rollback/0024_capture_events.sql drops exactly these.

CREATE TABLE IF NOT EXISTS capture_sessions (
    user_id       text        NOT NULL,
    session_id    text        NOT NULL,
    project       text        NOT NULL,
    client        text        NOT NULL,
    started_at    timestamptz NOT NULL DEFAULT now(),
    last_event_at timestamptz NOT NULL DEFAULT now(),
    ended_at      timestamptz,
    summarized_at timestamptz,
    status        text        NOT NULL DEFAULT 'open',
    event_count   integer     NOT NULL DEFAULT 0,
    byte_count    integer     NOT NULL DEFAULT 0,
    PRIMARY KEY (user_id, session_id)
);

CREATE TABLE IF NOT EXISTS capture_events (
    user_id    text        NOT NULL,
    session_id text        NOT NULL,
    event_id   text        NOT NULL,
    seq        bigserial,
    ts         timestamptz NOT NULL DEFAULT now(),
    kind       text        NOT NULL,
    body       text        NOT NULL,
    PRIMARY KEY (user_id, session_id, event_id)
);

CREATE INDEX IF NOT EXISTS capture_events_session_idx
    ON capture_events (user_id, session_id, seq);
CREATE INDEX IF NOT EXISTS capture_sessions_recent_idx
    ON capture_sessions (user_id, last_event_at DESC);
