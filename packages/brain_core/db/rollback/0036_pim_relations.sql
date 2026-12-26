-- rollback/0036_pim_relations.sql — undo migrations/0036_pim_relations.sql. NOT run by migrate.py.
--
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 --single-transaction \
--        -f packages/brain_core/db/rollback/0036_pim_relations.sql
--
-- What is lost: relation types and the typed fields of relationships (`kind` stays), aliases, interaction sources, commitments and photo links.
-- Take the export first (the plain-file mirror carries them). Stop the eri-pim service first. An older binary refuses a mirror written
-- by a newer one (unknown fields): export with the NEW binary before rolling back only if you will rebuild with the new binary too.

DROP TABLE IF EXISTS pim.interaction_day;
DROP TABLE IF EXISTS pim.event_person_link;
DROP VIEW IF EXISTS pim.relation_edge_both;
DROP VIEW IF EXISTS pim.relation_edge;
DROP TABLE IF EXISTS pim.photo_link;
DROP TABLE IF EXISTS pim.commitment;
DROP INDEX IF EXISTS pim.pim_interaction_source_ref_idx;
ALTER TABLE pim.interaction DROP COLUMN IF EXISTS recording_consent;
ALTER TABLE pim.interaction DROP COLUMN IF EXISTS external_ref;
ALTER TABLE pim.interaction DROP COLUMN IF EXISTS occurred_at;
ALTER TABLE pim.interaction DROP COLUMN IF EXISTS source;
DROP TABLE IF EXISTS pim.person_alias;
DROP INDEX IF EXISTS pim.pim_relationship_typed_uniq;
ALTER TABLE pim.relationship DROP COLUMN IF EXISTS source;
ALTER TABLE pim.relationship DROP COLUMN IF EXISTS term_gender;
ALTER TABLE pim.relationship DROP COLUMN IF EXISTS side;
ALTER TABLE pim.relationship DROP COLUMN IF EXISTS type_code;
DROP TABLE IF EXISTS pim.relation_type;
DELETE FROM brain_settings WHERE key = 'pim.relations';
DELETE FROM schema_migrations WHERE version = '0036_pim_relations';
