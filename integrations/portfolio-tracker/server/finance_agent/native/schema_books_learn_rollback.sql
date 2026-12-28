-- Rolls back the learning audit. Only the memory of which categories were applied automatically is lost: the categories themselves
-- (finance.category_override), the suggestions and the movements are untouched.
DROP TABLE IF EXISTS finance.category_auto;
DELETE FROM finance.schema_version WHERE version = 974;
