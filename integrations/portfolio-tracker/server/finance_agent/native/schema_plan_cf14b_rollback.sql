-- Rollback of schema_plan_cf14b.sql: forgets the assignment rules of the activities (no transaction or other number is touched). Run it BEFORE schema_plan_cf14_rollback.sql. Safe to run twice.
DROP TABLE IF EXISTS finance.side_activity_rule;
