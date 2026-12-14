-- Rollback of schema_budget.sql (SPEC §932). Take a dump first if the call history matters.
DROP TABLE IF EXISTS finance.call_ledger, finance.call_run, finance.call_block, finance.connection_policy,
  finance.bank_flag, finance.account_ref;
