-- 0023_graph_exclusions.sql
--
-- Reference material kept out of the knowledge graph (SPEC 808 G1): a SiYuan notebook or page named here is not a graph
-- node, its text is not sent to entity extraction and it has no edges; it stays searchable. `scope` is the owner scope the
-- entry was made for, `source` is `siyuan_notebook` or `siyuan_page`, `ref` is the notebook or page id.
--
-- NEW TABLE only; nothing is backfilled and older images ignore it (mem0-api also creates it with CREATE TABLE IF NOT
-- EXISTS next to the other graph tables). IDEMPOTENT. REVERSIBLE: ../rollback/0023_graph_exclusions.sql.
-- Not applied automatically: run migrate.py (see README).

CREATE TABLE IF NOT EXISTS graph_exclusions (
    scope       text NOT NULL,
    source      text NOT NULL,
    ref         text NOT NULL,
    reason      text,
    set_by      text,
    created_at  timestamptz DEFAULT now(),
    PRIMARY KEY (source, ref)
);
