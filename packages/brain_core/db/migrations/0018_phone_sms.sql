-- 0018_phone_sms.sql
--
-- A per-person server copy of the SMS an ERI Messaggi app reads from its own phone (SPEC §360.7), so
-- the web dashboard shows them too. One row per message; the primary key makes a re-sent message a
-- no-op: msg_id = sha256(conversation key | direction | normalised body | second of the timestamp).
--
-- NEW TABLE and indexes only; nothing is backfilled and older images ignore it. IDEMPOTENT.
-- REVERSIBLE: ../rollback/0018_phone_sms.sql. Not applied automatically: run migrate.py (see README).

CREATE TABLE IF NOT EXISTS brain_phone_sms (
    user_id      text    NOT NULL,                    -- the person the phone belongs to (lowercase)
    msg_id       text    NOT NULL,
    conv_key     text    NOT NULL,                    -- the app's conversation key (number / short code / sender id)
    address      text    NOT NULL,
    direction    text    NOT NULL,                    -- in | out
    body         text    NOT NULL,
    ts_ms        bigint  NOT NULL,                    -- the provider's own date, UTC milliseconds
    is_mms       boolean NOT NULL DEFAULT false,
    received_at  bigint  NOT NULL,                    -- when the server stored it, UTC milliseconds
    PRIMARY KEY (user_id, msg_id)
);

CREATE INDEX IF NOT EXISTS brain_phone_sms_conv_idx ON brain_phone_sms (user_id, conv_key, ts_ms);
CREATE INDEX IF NOT EXISTS brain_phone_sms_ts_idx ON brain_phone_sms (user_id, ts_ms);
