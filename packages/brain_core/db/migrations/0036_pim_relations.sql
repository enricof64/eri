-- 0036_pim_relations.sql
--
-- ERI PIM, PHASE 8: the data model for the CRM side of Contacts (docs/dev/eri-pim-roadmap.md): typed relationships with a derived inverse
-- and a small family tree, aliases, an interaction timeline with a source, commitments (proposals), and the link to a photo
-- service's person. NOTHING reads or writes any of it yet: it is the model, ready, behind a setting that is OFF.
--
-- * ADDITIVE and idempotent; reversible: ../rollback/0036_pim_relations.sql. No existing column changes meaning: `relationship.kind` is
--   still the free text the external CRM gave (the golden prints it as `relationship.name`); `type_code`, `side`, `term_gender` and
--   `source` are new, and NULL / default for every row that exists.
-- * Direction: a row (person_id = A, other_id = B, type_code = T) reads "A is T of B". The inverse is DERIVED (the view
--   `relation_edge_both`), never stored twice, and inferred kinship (a parent's parent) is never stored at all.
-- * Nothing here holds a copy of a photo, a message, a mail or a call: a pointer (`external_ref`, `provider_person_id`) and a summary.

-- ── relation types ───────────────────────────────────────────────────────────
-- `is_canonical` marks the half of a pair that is written as a row (parent, not child); a symmetric type is canonical and its row is
-- written with the smaller person id first. `sided` says that `relationship.side` (maternal / paternal) means something for it.
CREATE TABLE IF NOT EXISTS pim.relation_type (
    code         text    PRIMARY KEY,
    inverse_code text    NOT NULL REFERENCES pim.relation_type (code) DEFERRABLE INITIALLY DEFERRED,
    is_symmetric boolean NOT NULL,
    is_canonical boolean NOT NULL,
    category     text    NOT NULL CHECK (category IN ('family', 'social', 'work', 'other')),
    sided        boolean NOT NULL DEFAULT false,
    CHECK (NOT is_symmetric OR (inverse_code = code AND is_canonical))
);

INSERT INTO pim.relation_type (code, inverse_code, is_symmetric, is_canonical, category, sided) VALUES
    ('partner',          'partner',          true,  true,  'family', false),
    ('spouse',           'spouse',           true,  true,  'family', false),
    ('parent',           'child',            false, true,  'family', false),
    ('child',            'parent',           false, false, 'family', false),
    ('sibling',          'sibling',          true,  true,  'family', false),
    ('grandparent',      'grandchild',       false, true,  'family', true),
    ('grandchild',       'grandparent',      false, false, 'family', true),
    ('uncle_aunt',       'nibling',          false, true,  'family', true),
    ('nibling',          'uncle_aunt',       false, false, 'family', true),
    ('cousin',           'cousin',           true,  true,  'family', true),
    ('parent_in_law',    'child_in_law',     false, true,  'family', false),
    ('child_in_law',     'parent_in_law',    false, false, 'family', false),
    ('sibling_in_law',   'sibling_in_law',   true,  true,  'family', false),
    ('friend',           'friend',           true,  true,  'social', false),
    ('colleague',        'colleague',        true,  true,  'work',   false),
    ('neighbour',        'neighbour',        true,  true,  'social', false),
    ('acquaintance',     'acquaintance',     true,  true,  'social', false),
    ('other',            'other',            true,  true,  'other',  false)
ON CONFLICT (code) DO NOTHING;

-- ── relationships: typed, with a side and a kinship term ─────────────────────
ALTER TABLE pim.relationship ADD COLUMN IF NOT EXISTS type_code text REFERENCES pim.relation_type (code);
ALTER TABLE pim.relationship ADD COLUMN IF NOT EXISTS side text CHECK (side IN ('maternal', 'paternal'));
-- the grammatical gender of the kinship term for the ELDER party only ('f' -> "nonna", 'm' -> "nonno"): ERI keeps no gender for a
-- person, and kinship words in several languages carry one; absent means "either", and a request that could be either asks
ALTER TABLE pim.relationship ADD COLUMN IF NOT EXISTS term_gender text CHECK (term_gender IN ('f', 'm'));
ALTER TABLE pim.relationship ADD COLUMN IF NOT EXISTS source text NOT NULL DEFAULT 'manual' CHECK (source IN ('manual', 'import', 'proposed'));
-- the same edge twice, exactly: refused. (That a symmetric pair or a stored inverse is the same fact as an existing row is a rule across
-- tables: the service writes the canonical orientation and the views collapse what an import wrote the other way round.)
CREATE UNIQUE INDEX IF NOT EXISTS pim_relationship_typed_uniq
    ON pim.relationship (person_id, other_id, type_code, coalesce(side, '')) WHERE type_code IS NOT NULL;

-- All edges once, in the canonical orientation (a stored `child` row is shown as the `parent` row it implies); a reciprocal pair that an
-- import wrote in both directions collapses to one, keeping the kinship word if either spelling had it. (A symmetric one is shown with
-- the smaller id first, whichever way it was written.)
CREATE OR REPLACE VIEW pim.relation_edge AS
SELECT a AS person_id, b AS other_id, code AS type_code, side, max(term_gender) AS term_gender
  FROM (
    SELECT CASE WHEN t.is_symmetric THEN least(r.person_id, r.other_id) WHEN t.is_canonical THEN r.person_id ELSE r.other_id END AS a,
           CASE WHEN t.is_symmetric THEN greatest(r.person_id, r.other_id) WHEN t.is_canonical THEN r.other_id ELSE r.person_id END AS b,
           CASE WHEN t.is_canonical THEN t.code ELSE t.inverse_code END AS code,
           r.side, CASE WHEN t.is_canonical THEN r.term_gender END AS term_gender
      FROM pim.relationship r JOIN pim.relation_type t ON t.code = r.type_code
  ) e
 GROUP BY a, b, code, side;

-- Both readings of every edge, for walking the tree from one person: (A, B, parent) and (B, A, child); a symmetric one both ways round.
CREATE OR REPLACE VIEW pim.relation_edge_both AS
SELECT person_id, other_id, type_code, side, term_gender FROM pim.relation_edge
UNION
SELECT e.other_id, e.person_id, t.inverse_code, e.side, NULL::text
  FROM pim.relation_edge e JOIN pim.relation_type t ON t.code = e.type_code
;

-- ── aliases: nicknames and how somebody is called ────────────────────────────
-- `kind = 'label'` is a way of naming somebody that belongs to whoever uses it ("grandma Dora" as a person with two grandmothers
-- says it): `seen_by_person_id` is that speaker (the account's own `self` person), NULL for a name anyone would use.
CREATE TABLE IF NOT EXISTS pim.person_alias (
    id                 bigint GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
    person_id          bigint NOT NULL REFERENCES pim.person (id) ON DELETE CASCADE,
    alias              text   NOT NULL CHECK (alias <> ''),
    alias_norm         text   NOT NULL CHECK (alias_norm <> ''),     -- lower-case, accents folded, one space: made by the service
    kind               text   NOT NULL DEFAULT 'nickname' CHECK (kind IN ('nickname', 'label', 'former_name')),
    seen_by_person_id  bigint REFERENCES pim.person (id) ON DELETE CASCADE
);
CREATE UNIQUE INDEX IF NOT EXISTS pim_person_alias_uniq ON pim.person_alias (person_id, alias_norm, coalesce(seen_by_person_id, 0));
CREATE INDEX IF NOT EXISTS pim_person_alias_norm_idx ON pim.person_alias (alias_norm);

-- ── interactions: where each came from ───────────────────────────────────────
-- `happened_at` (a date) stays what the /v1/crm contract reads; `occurred_at` is the exact instant when the source knows it.
ALTER TABLE pim.interaction ADD COLUMN IF NOT EXISTS source text NOT NULL DEFAULT 'manual'
    CHECK (source IN ('manual', 'call_note', 'call_transcript', 'messaging', 'mail', 'photo', 'import'));
ALTER TABLE pim.interaction ADD COLUMN IF NOT EXISTS occurred_at timestamptz;
-- a pointer into the source (a message id, a mail id, a photo-service asset id), never the text itself
ALTER TABLE pim.interaction ADD COLUMN IF NOT EXISTS external_ref text;
-- a recorded call exists only if the person says they have the right to record it; nothing is recorded by default
ALTER TABLE pim.interaction ADD COLUMN IF NOT EXISTS recording_consent text NOT NULL DEFAULT 'none' CHECK (recording_consent IN ('none', 'person_declares'));
-- a re-run of a mail or messaging ingest never doubles an interaction
CREATE UNIQUE INDEX IF NOT EXISTS pim_interaction_source_ref_idx ON pim.interaction (person_id, source, external_ref) WHERE external_ref IS NOT NULL;

-- ── commitments: what somebody asked, or what was promised ───────────────────
-- Born `proposed`. Only a person moves one to `open`, `done` or `dismissed`; that rule is the service's (a CHECK cannot know who is
-- asking), and the roadmap states it.
CREATE TABLE IF NOT EXISTS pim.commitment (
    id             bigint GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
    person_id      bigint NOT NULL REFERENCES pim.person (id) ON DELETE CASCADE,
    interaction_id bigint REFERENCES pim.interaction (id) ON DELETE SET NULL,
    text           text   NOT NULL CHECK (text <> ''),
    direction      text   NOT NULL CHECK (direction IN ('owed_by_me', 'owed_to_me')),
    due            date,
    status         text   NOT NULL DEFAULT 'proposed' CHECK (status IN ('proposed', 'open', 'done', 'dismissed')),
    proposed_by    text   NOT NULL DEFAULT 'person',
    created_at     timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS pim_commitment_open_idx ON pim.commitment (person_id, status);

-- ── the link to a person a photo service recognised ──────────────────────────
-- The link and nothing else: the service's person id inside the service's account. No photo, thumbnail or face data is kept here.
CREATE TABLE IF NOT EXISTS pim.photo_link (
    id                 bigint GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
    person_id          bigint NOT NULL REFERENCES pim.person (id) ON DELETE CASCADE,
    provider           text   NOT NULL DEFAULT 'immich',
    provider_account   text   NOT NULL,         -- whose library: two family members have two accounts and two id spaces
    provider_person_id text   NOT NULL,
    linked_by          text   NOT NULL DEFAULT 'person',
    created_at         timestamptz NOT NULL DEFAULT now(),
    UNIQUE (person_id, provider, provider_account, provider_person_id)
);

-- ── events linked to a person WITHOUT an invitation ─────────────────────────
-- An event can name a person in two different ways. ATTENDEE is an invitation (RFC 5545, scheduling: docs/dev/eri-pim.md, phase 6).
-- LINKED PERSON ("lunch with <name>") is not: the event carries the private property `X-ERI-LINKED-PERSON:urn:eri:person:<card uid>`,
-- which is not an address and which the scheduling code never reads and never copies into a message. THIS TABLE IS A DERIVED INDEX of that
-- property (the object's bytes are the truth, the mirror files carry them, `rebuild` and a re-index make the table again): it lets a
-- contact's page list its events and feeds the heatmap. Nothing here can cause a message.
CREATE TABLE IF NOT EXISTS pim.event_person_link (
    calendar_id bigint NOT NULL REFERENCES pim.calendar (id) ON DELETE CASCADE,
    uid         text   NOT NULL,
    person_id   bigint NOT NULL REFERENCES pim.person (id) ON DELETE CASCADE,
    PRIMARY KEY (calendar_id, uid, person_id)
);
CREATE INDEX IF NOT EXISTS pim_event_person_link_person_idx ON pim.event_person_link (person_id);

-- ── the heatmap of a person: things that happened together, per day ──────────
-- A DERIVED aggregate (rebuildable from the interactions, the linked events and the photo links; nothing is written only here).
-- `kind` is what happened: call, message, mail, meeting (an interaction or an event), note, photo. `n` is how many that day.
CREATE TABLE IF NOT EXISTS pim.interaction_day (
    person_id bigint  NOT NULL REFERENCES pim.person (id) ON DELETE CASCADE,
    day       date    NOT NULL,
    kind      text    NOT NULL CHECK (kind IN ('call', 'message', 'mail', 'meeting', 'event', 'note', 'photo')),
    n         integer NOT NULL CHECK (n > 0),
    PRIMARY KEY (person_id, day, kind)
);
CREATE INDEX IF NOT EXISTS pim_interaction_day_year_idx ON pim.interaction_day (person_id, day DESC);

-- ── the switch: OFF ──────────────────────────────────────────────────────────
INSERT INTO brain_settings (key, value)
VALUES ('pim.relations', jsonb_build_object('enabled', false, 'source', 'migration:0036_pim_relations'))
    ON CONFLICT (key) DO NOTHING;
