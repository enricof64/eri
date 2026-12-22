-- Rollback of schema_feed.sql (SPEC §935). The audit trail goes with it: take a dump first if it must be kept.
DROP TABLE IF EXISTS finance.feed_audit;
DROP TABLE IF EXISTS finance.feed_push;
DROP TABLE IF EXISTS finance.feed_optin;
