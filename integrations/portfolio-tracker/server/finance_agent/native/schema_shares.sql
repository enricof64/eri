-- ERI Finance shared ownership («Quote condivise»), docs/dev/eri-finance-shared-ownership.md: an item (a mortgage, a property, a company
-- participation, anything) held by several holders, each with a dated share. A holder is an ERI person (consent-based) or an external counterpart
-- (owner-asserted label, no account). Additive and idempotent (IF NOT EXISTS everywhere), applied only with FINANCE_SHARES_ENABLED by the shares
-- store (never by PgStore.ensure_schema). Rollback: schema_shares_rollback.sql. No existing table is altered; no transaction is touched.
-- Visibility is NOT decided here: the store hands a party the rows of an item and `shares/project.py` is the one place that decides what each party reads.

CREATE SCHEMA IF NOT EXISTS finance;

CREATE TABLE IF NOT EXISTS finance.shared_item (
  id           text PRIMARY KEY,
  owner        text NOT NULL,                               -- the person who recorded the item; the only one who writes its values and external shares
  kind         text NOT NULL CHECK (kind IN ('liability', 'asset', 'stake', 'other')),
  label        text NOT NULL,
  currency     char(3) NOT NULL,
  units_total  numeric(18, 4) CHECK (units_total IS NULL OR units_total > 0),   -- the denominator of quota shares
  status       text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'frozen', 'closed')),
  freeze_reason text NOT NULL DEFAULT '' CHECK (freeze_reason IN ('', 'dispute', 'deceased', 'departed')),
  frozen_by    text NOT NULL DEFAULT '',
  created_at   date NOT NULL
);
CREATE INDEX IF NOT EXISTS shared_item_owner_idx ON finance.shared_item (owner);

-- the total of the item as the owner publishes it (a balance for a liability, a value for an asset). Append-only.
CREATE TABLE IF NOT EXISTS finance.shared_item_value (
  id         bigserial PRIMARY KEY,
  item_id    text NOT NULL REFERENCES finance.shared_item (id) ON DELETE CASCADE,
  on_date    date NOT NULL,
  amount     numeric(16, 2) NOT NULL CHECK (amount >= 0),
  created_by text NOT NULL,
  UNIQUE (item_id, on_date)
);

-- a holder's proposed total: it changes nothing until the author accepts it
CREATE TABLE IF NOT EXISTS finance.shared_value_proposal (
  id          text PRIMARY KEY,
  item_id     text NOT NULL REFERENCES finance.shared_item (id) ON DELETE CASCADE,
  on_date     date NOT NULL,
  amount      numeric(16, 2) NOT NULL CHECK (amount >= 0),
  proposed_by text NOT NULL,
  state       text NOT NULL DEFAULT 'proposed' CHECK (state IN ('proposed', 'accepted', 'rejected')),
  decided_on  date
);
CREATE INDEX IF NOT EXISTS shared_value_proposal_item_idx ON finance.shared_value_proposal (item_id);

CREATE TABLE IF NOT EXISTS finance.shared_share (
  id           text PRIMARY KEY,
  item_id      text NOT NULL REFERENCES finance.shared_item (id) ON DELETE CASCADE,
  holder_kind  text NOT NULL CHECK (holder_kind IN ('brain_person', 'external')),
  person       text,                                        -- brain_person only
  label        text,                                        -- external only: free, optional, third-party data
  percent      numeric(7, 4) CHECK (percent IS NULL OR (percent > 0 AND percent <= 100)),
  units        numeric(18, 4) CHECK (units IS NULL OR units > 0),
  valid_from   date NOT NULL,
  valid_to     date,                                        -- exclusive end; NULL = open
  state        text NOT NULL CHECK (state IN ('proposed', 'accepted', 'declined', 'revoked', 'asserted', 'left')),
  visibility   text NOT NULL DEFAULT 'own' CHECK (visibility IN ('own', 'all')),
  supersedes   text,                                        -- the share row a proposal replaces once accepted
  proposed_by  text NOT NULL,
  decided_on   date,
  local_ref_kind text NOT NULL DEFAULT '' CHECK (local_ref_kind IN ('', 'asset', 'account')),   -- the HOLDER's own line that carries the whole item
  local_ref_id   text NOT NULL DEFAULT '',
  CHECK ((percent IS NOT NULL) <> (units IS NOT NULL)),     -- exactly one of percent or quota
  CHECK ((holder_kind = 'brain_person') = (person IS NOT NULL OR state = 'left')),
  CHECK (valid_to IS NULL OR valid_to >= valid_from)
);
CREATE INDEX IF NOT EXISTS shared_share_item_idx ON finance.shared_share (item_id);
CREATE INDEX IF NOT EXISTS shared_share_person_idx ON finance.shared_share (person);

-- how the flows (repayments, interest, costs, income) of an item are split when it is NOT the share. Dated; the parts name share holders by key.
CREATE TABLE IF NOT EXISTS finance.shared_rule (
  id         text PRIMARY KEY,
  item_id    text NOT NULL REFERENCES finance.shared_item (id) ON DELETE CASCADE,
  valid_from date NOT NULL,
  parts      jsonb NOT NULL,                                -- [{"key": "p:alice", "percent": "60"}, ...], the sum is 100
  created_by text NOT NULL
);
CREATE INDEX IF NOT EXISTS shared_rule_item_idx ON finance.shared_rule (item_id);

CREATE TABLE IF NOT EXISTS finance.shared_flow (
  id         text PRIMARY KEY,
  item_id    text NOT NULL REFERENCES finance.shared_item (id) ON DELETE CASCADE,
  on_date    date NOT NULL,
  kind       text NOT NULL CHECK (kind IN ('repayment', 'interest', 'cost', 'income')),
  cents      bigint NOT NULL CHECK (cents > 0),
  parts      jsonb NOT NULL,                                -- {"p:alice": cents, "x:<share id>": cents, "unlisted": cents}; the sum is `cents`
  created_by text NOT NULL
);
CREATE INDEX IF NOT EXISTS shared_flow_item_idx ON finance.shared_flow (item_id);

-- append-only: who did what to which row, never an amount, a label or a percentage
CREATE TABLE IF NOT EXISTS finance.shared_audit (
  id       bigserial PRIMARY KEY,
  at       timestamptz NOT NULL DEFAULT now(),
  item_id  text NOT NULL,
  share_id text NOT NULL DEFAULT '',
  actor    text NOT NULL,
  action   text NOT NULL
);
CREATE INDEX IF NOT EXISTS shared_audit_item_idx ON finance.shared_audit (item_id);

INSERT INTO finance.schema_version (version) VALUES (960) ON CONFLICT DO NOTHING;
