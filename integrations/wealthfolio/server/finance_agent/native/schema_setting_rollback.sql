-- Rollback of schema_setting.sql (SPEC §937). People without a row fall back to the bootstrap rule (FINANCE_NATIVE_USERS).
DROP TABLE IF EXISTS finance.person_setting;
