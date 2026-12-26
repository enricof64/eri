-- Rolls back slice C of the books. Only the agreed splits and the private parameters are lost: the movements are untouched and every figure returns to the
-- default (an equal share among the holders) once FINANCE_BOOKS_ATTRIBUTION is on, or to today's whole amounts while it is off.
DROP TABLE IF EXISTS finance.attribution_agreement;
DROP TABLE IF EXISTS finance.attribution_param;
DELETE FROM finance.schema_version WHERE version = 972;
