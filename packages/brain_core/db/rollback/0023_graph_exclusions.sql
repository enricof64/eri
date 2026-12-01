-- rollback/0023_graph_exclusions.sql — undo migrations/0023_graph_exclusions.sql. NOT run by migrate.py.
--
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 --single-transaction \
--        -f packages/brain_core/db/rollback/0023_graph_exclusions.sql
--
-- What is lost: the list of notebooks and pages kept out of the graph; reference material would enter the graph again at the
-- next rebuild (and be sent to entity extraction). Nothing else reads this table.

DROP TABLE IF EXISTS graph_exclusions;
DELETE FROM schema_migrations WHERE version = '0023_graph_exclusions';
