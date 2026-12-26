-- 0033_drop_mem0_leftovers.sql
--
-- STEP D of docs/dev/mem0-replacement.md. DO NOT MERGE before the 7-day observation of step C is over and the owner has said go.
--
-- Two tables nothing in this repository reads or writes any more:
--
--   memory_shadow_log   the shadow-mode log of the own-memory work (the old 0028, applied in production from a branch that was
--                       never merged: 10 rows of counts, 2026-12-06 to 2026-12-15). No code in main writes or reads it.
--   mem0migrations      mem0's own bookkeeping table (0 rows in production on 21/12).
--
-- * Each is dropped ONLY IF IT IS STILL WHAT THE PLAN SAYS: mem0migrations only when empty, memory_shadow_log only when it
--   has no row newer than 7 days. Otherwise a NOTICE is raised and the table is kept: a migration must not decide to
--   destroy data somebody started to use again.
-- * IDEMPOTENT (IF EXISTS / catalog guards). REVERSIBLE: ../rollback/0033_drop_mem0_leftovers.sql recreates mem0migrations empty (memory_shadow_log was never in a migration: not recreated).
-- * `mem0_memories` (the memories) is NOT touched. Renaming it is a separate decision (plan section 2).

DO $$
BEGIN
    IF to_regclass('mem0migrations') IS NOT NULL THEN
        IF EXISTS (SELECT 1 FROM mem0migrations LIMIT 1) THEN
            RAISE NOTICE '0033: mem0migrations is not empty, kept';
        ELSE
            DROP TABLE mem0migrations;
        END IF;
    END IF;
    IF to_regclass('memory_shadow_log') IS NOT NULL THEN
        IF EXISTS (SELECT 1 FROM memory_shadow_log WHERE at > now() - interval '7 days') THEN
            RAISE NOTICE '0033: memory_shadow_log has rows newer than 7 days, kept';
        ELSE
            DROP TABLE memory_shadow_log;
        END IF;
    END IF;
END
$$;
