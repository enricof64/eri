-- 0045_people_summary.sql
--
-- The short summary of a person ("who this is, how I know them, the facts that matter"), built from the CRM data of
-- eri-pim and kept beside it. DERIVED data with two exceptions: a text the owner wrote or pinned is theirs and is never
-- overwritten by a regeneration.
--
--   user_id      the owner scope of the person (a personal scope or a shared one), like every other table
--   person_id    the id of the person in eri-pim (`pim.person.id`); no foreign key: eri-pim is another service
--   summary      the text ('' = none yet)
--   pinned       true once the owner edited or pinned the text: only the owner changes it from then on
--   inputs_hash  hash of the canonical, filtered inputs the text was made from (a regeneration is skipped while it is equal)
--   generated_at when the model wrote it (NULL for a text written by hand)
--   edited_at    when the owner last wrote it
--   model        the model alias that wrote it (never a prompt, never an input)
--
-- Off until PEOPLE_SUMMARY_ENABLED is set: the table stays empty and nothing reads it.
-- IDEMPOTENT (IF NOT EXISTS). REVERSIBLE: ../rollback/0045_people_summary.sql.

CREATE TABLE IF NOT EXISTS people_summary (
    user_id      TEXT        NOT NULL,
    person_id    BIGINT      NOT NULL,
    summary      TEXT        NOT NULL DEFAULT '',
    pinned       BOOLEAN     NOT NULL DEFAULT false,
    inputs_hash  TEXT        NOT NULL DEFAULT '',
    generated_at TIMESTAMPTZ,
    edited_at    TIMESTAMPTZ,
    model        TEXT        NOT NULL DEFAULT '',
    PRIMARY KEY (user_id, person_id)
);
