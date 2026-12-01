-- 0025_wiki.sql
--
-- The native wiki (SPEC §806): the INDEX of a vault of Markdown files. The files
-- are the truth; every table here except wiki_page_versions can be rebuilt from
-- them (`python -m wikilib.rebuild`, or POST /v1/wiki/rebuild). The version
-- history is the one thing that exists only here: it is the safety net for a
-- write that raced an external edit (SPEC §806.6).
--
-- Safe on a live database, same rules as 0014_notes:
--
-- * NEW TABLES ONLY. No ALTER of an existing table, no backfill.
-- * IDEMPOTENT. IF NOT EXISTS everywhere; a second run is a no-op.
-- * NOTHING USES IT until WIKI_ENABLED=1: the routes answer 404 `wiki.disabled`.
-- * REVERSIBLE. ../rollback/0025_wiki.sql drops exactly these tables.
--
-- Lists (aliases, tags) and property maps are JSON text, not jsonb: they are read
-- whole and filtered in the service, and plain text keeps the same SQL runnable
-- offline (tests/wiki_sqlite_pg.py). Times are epoch seconds.

CREATE TABLE IF NOT EXISTS wiki_wikis (
    space        text   NOT NULL,          -- personal:<user> | shared:<scope> | ws_<ULID>
    slug         text   NOT NULL,
    title        text   NOT NULL,
    kind         text   NOT NULL DEFAULT 'custom',
    icon         text   NOT NULL DEFAULT '',
    graph        text   NOT NULL DEFAULT 'auto',   -- auto | include | exclude (SPEC §808.4)
    project_id   text,                     -- pr_<ULID> of the project this wiki belongs to
    meta         text   NOT NULL DEFAULT '{}',
    created      bigint NOT NULL,
    updated      bigint NOT NULL,
    PRIMARY KEY (space, slug)
);

CREATE INDEX IF NOT EXISTS wiki_wikis_project_idx ON wiki_wikis (project_id) WHERE project_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS wiki_pages (
    id           text   PRIMARY KEY,       -- ULID written in the front matter
    space        text   NOT NULL,
    wiki         text   NOT NULL,
    path         text   NOT NULL,          -- relative to the wiki folder, e.g. ops/disk.md
    title        text   NOT NULL,
    hash         text   NOT NULL,          -- sha256 of the file text: the reconciliation key
    rev          bigint NOT NULL DEFAULT 1,
    created      bigint NOT NULL,
    updated      bigint NOT NULL,
    type         text   NOT NULL DEFAULT '',
    status       text   NOT NULL DEFAULT '',
    project_id   text,                     -- `project:` of the page (SPEC §806.4b)
    graph        boolean NOT NULL DEFAULT true,
    ord          integer,
    aliases      text   NOT NULL DEFAULT '[]',
    tags         text   NOT NULL DEFAULT '[]',
    props        text   NOT NULL DEFAULT '{}',
    body         text   NOT NULL DEFAULT '',
    size         integer NOT NULL DEFAULT 0,
    deleted_at   bigint                    -- in the wiki trash since (NULL = live)
);

CREATE UNIQUE INDEX IF NOT EXISTS wiki_pages_path_idx ON wiki_pages (space, wiki, path);
CREATE INDEX IF NOT EXISTS wiki_pages_project_idx ON wiki_pages (project_id) WHERE project_id IS NOT NULL;

-- A link found in a page body: [[x]] (link), ![[x]] (embed). target_id is NULL while
-- the target does not resolve; target_text keeps what was written.
CREATE TABLE IF NOT EXISTS wiki_links (
    id           bigserial PRIMARY KEY,
    src          text   NOT NULL,
    kind         text   NOT NULL,          -- link | embed
    target_id    text,
    target_text  text   NOT NULL,
    anchor       text   NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS wiki_links_src_idx ON wiki_links (src);
CREATE INDEX IF NOT EXISTS wiki_links_target_idx ON wiki_links (target_id) WHERE target_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS wiki_page_versions (
    id           bigserial PRIMARY KEY,
    page_id      text   NOT NULL,
    rev          bigint NOT NULL,
    text         text   NOT NULL,          -- the whole file (front matter + body) at that revision
    who          text   NOT NULL DEFAULT '',
    source       text   NOT NULL DEFAULT 'app',   -- app | assistant | scan | import | restore
    conflict     boolean NOT NULL DEFAULT false,
    at           bigint NOT NULL
);

-- Not unique: a conflict copy (SPEC §806.3) shares the revision it lost against.
CREATE INDEX IF NOT EXISTS wiki_versions_page_idx ON wiki_page_versions (page_id, rev);
