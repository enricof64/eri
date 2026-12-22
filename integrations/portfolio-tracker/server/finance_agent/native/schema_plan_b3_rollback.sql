-- Rollback of schema_plan_b3.sql. category_rule keeps its original columns and rows.
DROP TABLE IF EXISTS finance.category_correction;
DROP TABLE IF EXISTS finance.category_override;
DROP TABLE IF EXISTS finance.category_suggestion;
ALTER TABLE finance.category_rule DROP CONSTRAINT IF EXISTS category_rule_origin_check;
ALTER TABLE finance.category_rule DROP CONSTRAINT IF EXISTS category_rule_mode_check;
DROP INDEX IF EXISTS finance.category_rule_person_idx;
ALTER TABLE finance.category_rule DROP COLUMN IF EXISTS created_at;
ALTER TABLE finance.category_rule DROP COLUMN IF EXISTS last_hit;
ALTER TABLE finance.category_rule DROP COLUMN IF EXISTS hits;
ALTER TABLE finance.category_rule DROP COLUMN IF EXISTS enabled;
ALTER TABLE finance.category_rule DROP COLUMN IF EXISTS mode;
ALTER TABLE finance.category_rule DROP COLUMN IF EXISTS origin;
ALTER TABLE finance.category_rule DROP COLUMN IF EXISTS conditions;
ALTER TABLE finance.category_rule DROP COLUMN IF EXISTS person;
