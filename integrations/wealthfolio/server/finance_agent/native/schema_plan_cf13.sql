-- ERI Finance cash flow, slice CF13 (docs/dev/eri-finance-cashflow.md Appendix A.2.2): the person's saved debt-payoff what-if (`debt_plan`: the strategy, the extra payment per
-- month, whether freed minimums roll, an optional custom order). Additive and idempotent, applied by PgStore.ensure_schema() only with FINANCE_PLAN_ENABLED. Rollback:
-- schema_plan_cf13_rollback.sql. ONE row per person; ids and cents only. It never feeds the spendable amount: `D` holds the MINIMUMS only (A.2.2), the extra is shown as a
-- contribution of the person's own and counts in `G` only if they set it as a standing payment.

CREATE SCHEMA IF NOT EXISTS finance;

CREATE TABLE IF NOT EXISTS finance.debt_plan (
  person                text PRIMARY KEY,
  strategy              text NOT NULL DEFAULT 'avalanche' CHECK (strategy IN ('snowball', 'avalanche', 'custom')),
  extra_cents           bigint NOT NULL DEFAULT 0 CHECK (extra_cents >= 0),
  roll_freed_minimums   boolean NOT NULL DEFAULT true,
  custom_order          text NOT NULL DEFAULT '',
  updated_at            timestamptz NOT NULL DEFAULT now()
);
