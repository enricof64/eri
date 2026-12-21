-- rollback/0032_memory_extract_queue.sql — undo migrations/0032_memory_extract_queue.sql. NOT run by migrate.py.
--
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 --single-transaction \
--        -f packages/brain_core/db/rollback/0032_memory_extract_queue.sql
--
-- What is lost: the parked, not yet extracted messages (their callers were told `extraction_error` when they were parked).

DROP TABLE IF EXISTS memory_extract_queue;

DELETE FROM schema_migrations WHERE version = '0032_memory_extract_queue';
