-- ERI Finance assets («Beni»), SPEC 922.2: the native sidecar of assets, owners, valuations, liability terms, links, rules and provider settings.
-- Additive and idempotent (IF NOT EXISTS everywhere), applied only with FINANCE_ASSETS_ENABLED by the assets store (never by PgStore.ensure_schema).
-- Rollback: schema_assets_rollback.sql. Every row is reachable only through finance.asset_owner (the caller's own rows); no transaction is touched.

CREATE SCHEMA IF NOT EXISTS finance;

CREATE TABLE IF NOT EXISTS finance.asset (
  id                   text PRIMARY KEY,
  scope                text NOT NULL,                       -- person:<p> | joint:<group>
  person               text NOT NULL,                       -- the creator
  name                 text NOT NULL,
  category             text NOT NULL CHECK (category IN ('real_estate', 'vehicle', 'watch', 'precious_metal', 'art', 'collection', 'jewellery', 'business', 'other')),
  subtype              text,
  currency             char(3) NOT NULL,
  status               text NOT NULL DEFAULT 'held' CHECK (status IN ('held', 'sold', 'archived')),
  acquired_on          date,
  disposed_on          date,
  purchase             jsonb,
  rental               jsonb,
  attributes           jsonb NOT NULL DEFAULT '{}',
  review_interval_days integer NOT NULL DEFAULT 365 CHECK (review_interval_days BETWEEN 1 AND 3660),
  notes                text NOT NULL DEFAULT '',
  provider             text,                                -- the wrapper sidecar: the name and the value history come from the provider
  provider_asset_id    text,
  created_at           timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS asset_provider_uniq ON finance.asset (person, provider, provider_asset_id) WHERE provider IS NOT NULL;

CREATE TABLE IF NOT EXISTS finance.asset_owner (
  asset_id      text NOT NULL REFERENCES finance.asset (id) ON DELETE CASCADE,
  person        text NOT NULL,
  share_percent numeric(5, 2) NOT NULL CHECK (share_percent > 0 AND share_percent <= 100),
  PRIMARY KEY (asset_id, person)
);
CREATE INDEX IF NOT EXISTS asset_owner_person_idx ON finance.asset_owner (person);

CREATE TABLE IF NOT EXISTS finance.asset_valuation (
  id          bigserial PRIMARY KEY,
  asset_id    text NOT NULL REFERENCES finance.asset (id) ON DELETE CASCADE,
  on_date     date NOT NULL,
  amount      numeric(16, 2) NOT NULL CHECK (amount >= 0),
  currency    char(3) NOT NULL,
  source      text NOT NULL,                                -- manual | purchase | appraisal | import:<id> | provider:<id>
  kind        text NOT NULL CHECK (kind IN ('declared', 'estimate')),
  accepted    boolean NOT NULL DEFAULT true,
  note        text NOT NULL DEFAULT '',
  range_low   numeric(16, 2),
  range_high  numeric(16, 2),
  method      text NOT NULL DEFAULT '',
  created_by  text NOT NULL DEFAULT '',
  created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS asset_valuation_asset_idx ON finance.asset_valuation (asset_id, on_date);

-- no foreign key to finance.account: a wrapper liability is a provider id that is not in that table (the code checks `kind = 'loan'` for native)
CREATE TABLE IF NOT EXISTS finance.liability_terms (
  account_id         text PRIMARY KEY,
  person             text NOT NULL,
  principal_initial  numeric(16, 2),
  principal_residual numeric(16, 2),
  residual_as_of     date,
  rate_annual        numeric(7, 4),
  rate_kind          text CHECK (rate_kind IS NULL OR rate_kind IN ('fixed', 'variable')),
  instalment         numeric(16, 2),
  instalment_every   text CHECK (instalment_every IS NULL OR instalment_every IN ('month', 'quarter', 'year')),
  maturity_date      date,
  next_due           date,
  source             text NOT NULL DEFAULT 'manual' CHECK (source IN ('manual', 'bank', 'wealthfolio'))
);
CREATE INDEX IF NOT EXISTS liability_terms_person_idx ON finance.liability_terms (person);

CREATE TABLE IF NOT EXISTS finance.asset_link (
  id                 bigserial PRIMARY KEY,
  kind               text NOT NULL CHECK (kind IN ('liability', 'account', 'document', 'project', 'transaction', 'invoice_payment')),
  asset_id           text REFERENCES finance.asset (id) ON DELETE CASCADE,   -- NULL only for an invoice_payment between two movements
  target_id          text NOT NULL,
  role               text NOT NULL DEFAULT '',
  allocation_percent numeric(5, 2) CHECK (allocation_percent IS NULL OR (allocation_percent > 0 AND allocation_percent <= 100)),
  cost_kind          text NOT NULL DEFAULT '',
  origin             text NOT NULL DEFAULT 'manual' CHECK (origin IN ('manual', 'rule', 'account_default')),
  confirmed          boolean NOT NULL DEFAULT true,
  created_by         text NOT NULL DEFAULT '',
  created_at         timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS asset_link_uniq ON finance.asset_link (kind, asset_id, target_id) WHERE asset_id IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS asset_link_orphan_uniq ON finance.asset_link (kind, target_id, created_by) WHERE asset_id IS NULL;
-- a transaction is linked to at most ONE asset: no double count in any profitability figure
CREATE UNIQUE INDEX IF NOT EXISTS asset_link_tx_one ON finance.asset_link (target_id) WHERE kind = 'transaction';
CREATE INDEX IF NOT EXISTS asset_link_asset_idx ON finance.asset_link (asset_id, kind);

CREATE TABLE IF NOT EXISTS finance.asset_rule (
  id        bigserial PRIMARY KEY,
  asset_id  text NOT NULL REFERENCES finance.asset (id) ON DELETE CASCADE,
  person    text NOT NULL,
  match     jsonb NOT NULL,                                 -- account, normalised substring, amount range
  cost_kind text NOT NULL,
  enabled   boolean NOT NULL DEFAULT true
);
CREATE INDEX IF NOT EXISTS asset_rule_asset_idx ON finance.asset_rule (asset_id);

CREATE TABLE IF NOT EXISTS finance.valuation_setting (
  asset_id    text NOT NULL REFERENCES finance.asset (id) ON DELETE CASCADE,
  provider    text NOT NULL,
  enabled     boolean NOT NULL DEFAULT true,
  auto_accept boolean NOT NULL DEFAULT false,
  last_ok_at  timestamptz,
  last_error  text NOT NULL DEFAULT '',
  PRIMARY KEY (asset_id, provider)
);

-- one row per provider call: which provider, which asset, when. Never the response body, never the request.
CREATE TABLE IF NOT EXISTS finance.valuation_audit (
  id       bigserial PRIMARY KEY,
  asset_id text NOT NULL,
  provider text NOT NULL,
  at       timestamptz NOT NULL DEFAULT now(),
  ok       boolean NOT NULL
);

-- the health of a valuation PROVIDER (not of an account, so not `finance.data_health`, whose key is an account): one row per provider id,
-- written by every refresh; a failing provider shows here and blocks nothing.
CREATE TABLE IF NOT EXISTS finance.provider_health (
  provider   text PRIMARY KEY,
  state      text NOT NULL DEFAULT 'ok' CHECK (state IN ('ok', 'error')),
  last_ok_at timestamptz,
  checked_at timestamptz NOT NULL DEFAULT now(),
  last_error text NOT NULL DEFAULT ''
);

-- SPEC 922.13: the dated running costs and income a person types for a property when no bank movement carries them (one amount, or a series).
-- The acquisition breakdown lives in finance.asset.purchase (jsonb, key `lines`), so it needs no table.
CREATE TABLE IF NOT EXISTS finance.asset_line (
  id         bigserial PRIMARY KEY,
  asset_id   text NOT NULL REFERENCES finance.asset (id) ON DELETE CASCADE,
  section    text NOT NULL CHECK (section IN ('cost', 'income')),
  kind       text NOT NULL,
  amount     numeric(16, 2) NOT NULL CHECK (amount > 0),
  on_date    date NOT NULL,
  until      date,
  every      text CHECK (every IS NULL OR every IN ('month', 'quarter', 'year')),
  note       text NOT NULL DEFAULT '',
  created_by text NOT NULL DEFAULT '',
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS asset_line_asset_idx ON finance.asset_line (asset_id, on_date);

INSERT INTO finance.schema_version (version) VALUES (922) ON CONFLICT DO NOTHING;
