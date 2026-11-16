-- rollback/0004_brain_insights.sql — undo migrations/0004_brain_insights.sql. NOT run by migrate.py.
--
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 --single-transaction \
--        -f packages/brain_core/db/rollback/0004_brain_insights.sql
--
-- What is lost: the generated insights (scripts/insights.py regenerates them)
-- and the record of which ones people dismissed (insight_dismissals: that part
-- is NOT regenerable, a dismissed insight may come back). Nothing else refers
-- to these tables. Rolling the IMAGES back never needs this file.

DROP TABLE IF EXISTS insight_dismissals;
DROP TABLE IF EXISTS brain_insights;

DELETE FROM schema_migrations WHERE version = '0004_brain_insights';
