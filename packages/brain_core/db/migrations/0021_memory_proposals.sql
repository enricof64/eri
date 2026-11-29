-- 0021_memory_proposals.sql
--
-- Facts that a document suggests but that must NOT become memories by themselves (preferences, health, identity,
-- relationships, facts about another person or a household member, anything from a document the classifier doubted)
-- wait here for a person's «yes» (SPEC: memories from documents, B2). A SEPARATE table on purpose: a `proposed` state on
-- mem0_memories would oblige every reader of memories (search, ask, prefetch, graph, summaries, exports, the apps) to filter
-- it, and the first one that forgot would leak it. Nothing that reads memories reads this.
--
-- NEW TABLE and indexes only; nothing is backfilled and older images ignore it. IDEMPOTENT.
-- REVERSIBLE: ../rollback/0021_memory_proposals.sql. Not applied automatically: run migrate.py (see README).

CREATE TABLE IF NOT EXISTS memory_proposals (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id         text NOT NULL,
    fact            text NOT NULL,
    category        text,
    subject         text NOT NULL DEFAULT 'owner' CHECK (subject IN ('owner', 'household', 'third')),
    subject_ref     text,
    speech_act      text,
    evidence        text,
    fact_key        text,
    valid_from      text,
    confidence      real,
    reason          text NOT NULL,
    source          text,
    doc_id          text,
    title           text,
    content_hash    text,
    distill_version text,
    classification  jsonb,
    fact_hash       text NOT NULL,
    status          text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'confirmed', 'rejected', 'expired')),
    created_at      timestamptz NOT NULL DEFAULT now(),
    expires_at      timestamptz NOT NULL DEFAULT now() + interval '60 days',
    decided_at      timestamptz,
    decided_by      text,
    memory_id       text
);

-- re-running the distiller never duplicates a proposal, and a rejected one is not proposed again for the same document version
CREATE UNIQUE INDEX IF NOT EXISTS memory_proposals_uniq ON memory_proposals (user_id, COALESCE(doc_id, ''), COALESCE(content_hash, ''), fact_hash);
CREATE INDEX IF NOT EXISTS memory_proposals_user_status ON memory_proposals (user_id, status, created_at);
CREATE INDEX IF NOT EXISTS memory_proposals_doc ON memory_proposals (user_id, doc_id) WHERE doc_id IS NOT NULL;
