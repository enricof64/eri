-- rollback/0025_wiki.sql — undo migrations/0025_wiki.sql. NOT run by migrate.py.
--
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 --single-transaction \
--        -f packages/brain_core/db/rollback/0025_wiki.sql
--
-- What is lost: the index (rebuildable from the vault) and the version history of
-- the pages (NOT rebuildable). The Markdown files in WIKI_ROOT are untouched.

DROP TABLE IF EXISTS wiki_page_versions;
DROP TABLE IF EXISTS wiki_links;
DROP TABLE IF EXISTS wiki_pages;
DROP TABLE IF EXISTS wiki_wikis;

DELETE FROM schema_migrations WHERE version = '0025_wiki';
