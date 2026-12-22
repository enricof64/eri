-- Rolls back slice B of the books. Only the tree and the audit of runs are lost: rules, overrides, suggestions and movements are untouched.
DROP TABLE IF EXISTS finance.rule_match;
DROP TABLE IF EXISTS finance.classification_run;
DROP TABLE IF EXISTS finance.category;
DELETE FROM finance.schema_version WHERE version = 971;
