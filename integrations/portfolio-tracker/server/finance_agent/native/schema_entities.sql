-- ERI Finance participations and companies («Beni», SPEC 926.2): entities, their members and register, equity stakes, shareholder loans.
-- Additive and idempotent. Applied ONLY with FINANCE_ENTITIES_ENABLED (and the assets), by the entities store, after schema.sql and schema_assets.sql
-- (never by PgStore.ensure_schema and never by PgAssets). Rollback: schema_entities_rollback.sql.
-- Deviation from the spec text, on purpose: no `entity_id` column is added to finance.asset or finance.account. The native account table and the asset
-- statements of SPEC 922 are left untouched (a wrapper account is not even a row of finance.account); what an entity holds is the reference table
-- `finance.entity_holding` below, which works for both.

CREATE SCHEMA IF NOT EXISTS finance;

-- a stake is an asset of category 'equity_stake': the 922 category CHECK gains the value (drop and re-add: idempotent)
ALTER TABLE finance.asset DROP CONSTRAINT IF EXISTS asset_category_check;
ALTER TABLE finance.asset ADD CONSTRAINT asset_category_check
  CHECK (category IN ('real_estate', 'vehicle', 'watch', 'precious_metal', 'art', 'collection', 'jewellery', 'business', 'other', 'equity_stake'));

CREATE TABLE IF NOT EXISTS finance.entity (
  id           text PRIMARY KEY,
  name         text NOT NULL,
  kind         text NOT NULL CHECK (kind IN ('company', 'vehicle', 'partnership', 'other')),
  currency     char(3) NOT NULL,
  status       text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'closed')),
  equity       numeric(16, 2),                              -- the net equity as the owner declared it
  equity_as_of date,
  created_by   text NOT NULL,
  created_at   timestamptz NOT NULL DEFAULT now()
);

-- the scope `entity:<id>` is readable ONLY by accepted members; a pending invitation shows its holder the name and nothing else
CREATE TABLE IF NOT EXISTS finance.entity_member (
  entity_id   text NOT NULL REFERENCES finance.entity (id) ON DELETE CASCADE,
  person      text NOT NULL,
  role        text NOT NULL CHECK (role IN ('owner', 'member')),
  accepted    boolean NOT NULL DEFAULT false,
  invited_by  text NOT NULL DEFAULT '',
  accepted_at timestamptz,
  PRIMARY KEY (entity_id, person)
);
CREATE INDEX IF NOT EXISTS entity_member_person_idx ON finance.entity_member (person);

CREATE TABLE IF NOT EXISTS finance.shareholder (
  id           text PRIMARY KEY,
  entity_id    text NOT NULL REFERENCES finance.entity (id) ON DELETE CASCADE,
  kind         text NOT NULL CHECK (kind IN ('eri_member', 'external', 'treasury')),
  person       text,                                        -- eri_member only
  label        text,                                        -- free and optional: an external holder is NOT a user
  percent      numeric(7, 4) NOT NULL CHECK (percent >= 0 AND percent <= 100),
  units        numeric(18, 4),
  unit_nominal numeric(16, 4),
  as_of        date NOT NULL,
  note         text
);
CREATE INDEX IF NOT EXISTS shareholder_entity_idx ON finance.shareholder (entity_id);
CREATE UNIQUE INDEX IF NOT EXISTS shareholder_person_uniq ON finance.shareholder (entity_id, person) WHERE person IS NOT NULL;

-- the sidecar of an equity_stake asset (the value history, owners and links are the 922 ones)
CREATE TABLE IF NOT EXISTS finance.stake (
  asset_id         text PRIMARY KEY REFERENCES finance.asset (id) ON DELETE CASCADE,
  entity_id        text REFERENCES finance.entity (id) ON DELETE SET NULL,
  entity_name      text NOT NULL,
  stake_percent    numeric(7, 4) CHECK (stake_percent IS NULL OR (stake_percent >= 0 AND stake_percent <= 100)),   -- typed, when no register row is linked
  shareholder_id   text REFERENCES finance.shareholder (id) ON DELETE SET NULL,
  units            numeric(18, 4),
  cost_basis       numeric(16, 2) NOT NULL DEFAULT 0 CHECK (cost_basis >= 0),                                      -- the INITIAL basis; movements adjust it
  valuation_method text NOT NULL DEFAULT 'stake_value' CHECK (valuation_method IN ('stake_value', 'net_equity', 'historical_cost'))
);

CREATE TABLE IF NOT EXISTS finance.shareholder_loan (
  id                 text PRIMARY KEY,
  asset_id           text NOT NULL REFERENCES finance.asset (id) ON DELETE CASCADE,
  entity_id          text REFERENCES finance.entity (id) ON DELETE SET NULL,
  principal_initial  numeric(16, 2) NOT NULL CHECK (principal_initial >= 0),
  principal_residual numeric(16, 2) NOT NULL CHECK (principal_residual >= 0),
  residual_as_of     date NOT NULL,
  rate_annual        numeric(7, 4),
  maturity_date      date,
  subordinated       boolean NOT NULL DEFAULT false
);
CREATE INDEX IF NOT EXISTS shareholder_loan_asset_idx ON finance.shareholder_loan (asset_id);

-- the money flows of a stake, as they were when the person linked the movement (kind, day, amount): the basis and the returns never depend on how far back the
-- bank feed can be read. The link itself is the 922 `asset_link` row (kind 'transaction'): one movement, one asset.
CREATE TABLE IF NOT EXISTS finance.stake_flow (
  asset_id text NOT NULL REFERENCES finance.asset (id) ON DELETE CASCADE,
  tx_id    text NOT NULL,
  kind     text NOT NULL CHECK (kind IN ('dividend', 'capital_return', 'capital_contribution', 'shareholder_loan_out', 'shareholder_loan_repayment', 'shareholder_loan_interest', 'fee')),
  day      date NOT NULL,
  amount   numeric(16, 2) NOT NULL CHECK (amount > 0),
  PRIMARY KEY (asset_id, tx_id)
);

-- what an entity holds: one of the member's assets (a 922 asset id) or one of their accounts (a native account id or a provider id: no foreign key).
-- A held item is counted through the stake, never in the personal totals.
CREATE TABLE IF NOT EXISTS finance.entity_holding (
  entity_id text NOT NULL REFERENCES finance.entity (id) ON DELETE CASCADE,
  kind      text NOT NULL CHECK (kind IN ('asset', 'account')),
  ref_id    text NOT NULL,
  person    text NOT NULL,                                  -- the member who linked it (and the only one who reads its own value)
  PRIMARY KEY (kind, ref_id)
);
CREATE INDEX IF NOT EXISTS entity_holding_entity_idx ON finance.entity_holding (entity_id);

INSERT INTO finance.schema_version (version) VALUES (926) ON CONFLICT DO NOTHING;
