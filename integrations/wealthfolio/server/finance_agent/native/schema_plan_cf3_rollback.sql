-- Rollback of schema_plan_cf3.sql: the occurrences are derived, so dropping the decisions only forgets what the person decided (a skipped
-- occurrence, a bill marked as paid, a confirmed or refused payment); every number goes back to what the dates alone say. Safe to run twice.
DROP INDEX IF EXISTS finance.expected_occurrence_person_idx;
DROP INDEX IF EXISTS finance.expected_occurrence_tx_uq;
DROP INDEX IF EXISTS finance.expected_occurrence_state_uq;
DROP TABLE IF EXISTS finance.expected_occurrence;
