-- 0027_graph_prompt_version.sql
--
-- Which prompt produced a graph-extraction cache row (SPEC §827). NULL = `g1`, the original prompt.
--
-- Safe on a live database:
-- * ONE NULLABLE COLUMN on each of the two cache tables; no default, no backfill, no rewrite of existing rows.
-- * IDEMPOTENT. IF EXISTS / IF NOT EXISTS: the cache tables are also created at run time by mem0-api, so a fresh
--   database may not have them yet (mem0-api adds the column itself in that case).
-- * NOTHING READS IT for the cache hit test, which stays md5(text): a prompt change never invalidates a row.
--   It only orders the optional backfill (graph_backfill.py, off by default).
-- * REVERSIBLE. ../rollback/0027_graph_prompt_version.sql drops the two columns.

ALTER TABLE IF EXISTS mem_graph_cache ADD COLUMN IF NOT EXISTS prompt_version TEXT;
ALTER TABLE IF EXISTS doc_graph_cache ADD COLUMN IF NOT EXISTS prompt_version TEXT;
