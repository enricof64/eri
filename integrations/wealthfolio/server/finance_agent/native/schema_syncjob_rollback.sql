-- Rollback of schema_syncjob.sql (G4). The bank data itself is not touched.
DROP TABLE IF EXISTS finance.sync_status, finance.sync_alarm, finance.sync_pass;
