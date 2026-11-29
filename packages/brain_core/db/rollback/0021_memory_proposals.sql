-- rollback/0021_memory_proposals.sql — undo migrations/0021_memory_proposals.sql. NOT run by migrate.py.
--
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 --single-transaction \
--        -f packages/brain_core/db/rollback/0021_memory_proposals.sql
--
-- What is lost: the pending, rejected and expired proposals (and the record of which were rejected, so a rejected
-- fact could be proposed again). Memories already created by a confirmation stay: they are rows of mem0_memories.
-- Turn the proposal writer off first (DISTILL_CLASSIFY=shadow or off) or the ingest logs failed proposal writes.

DROP TABLE IF EXISTS memory_proposals;
DELETE FROM schema_migrations WHERE version = '0021_memory_proposals';
