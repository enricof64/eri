-- ERI Finance native store (SPEC §904): schema `finance`.
-- Idempotent: every statement is IF NOT EXISTS, safe to run at every start.
-- Applied by `PgStore.ensure_schema()` with the OWNER role of this schema (sql/finance-native-role.sql),
-- never with the role of another database. Every row that belongs to somebody carries a person or a scope:
-- `person:<id>` | `joint:<group>` | `household` (docs/design/2026-12-finance-evolution.md §6).

CREATE SCHEMA IF NOT EXISTS finance;

CREATE TABLE IF NOT EXISTS finance.schema_version (
  version    integer PRIMARY KEY,
  applied_at timestamptz NOT NULL DEFAULT now()
);

-- one consent given at one bank, through one provider
CREATE TABLE IF NOT EXISTS finance.connection (
  id                 text PRIMARY KEY,                 -- the provider's session id
  person             text NOT NULL,
  provider           text NOT NULL,
  institution_id     text NOT NULL DEFAULT '',
  institution_name   text NOT NULL DEFAULT '',
  consent_expires_at timestamptz,
  state              text NOT NULL DEFAULT 'ok' CHECK (state IN ('ok', 'error', 'expired', 'pending')),
  last_ok_at         timestamptz,
  last_error         text NOT NULL DEFAULT '',
  created_at         timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS connection_person_idx ON finance.connection (person);

CREATE TABLE IF NOT EXISTS finance.account (
  id            text PRIMARY KEY,
  person        text NOT NULL,
  name          text NOT NULL,
  kind          text NOT NULL DEFAULT 'bank' CHECK (kind IN ('bank', 'savings', 'investment', 'cash', 'loan', 'other')),
  currency      char(3) NOT NULL DEFAULT 'EUR',
  tipo          text NOT NULL DEFAULT 'personale' CHECK (tipo IN ('personale', 'cointestato')),
  titolari      text[] NOT NULL DEFAULT '{}',
  connection_id text REFERENCES finance.connection (id) ON DELETE SET NULL,
  source_uid    text NOT NULL DEFAULT '',
  mask          text NOT NULL DEFAULT '',              -- last four characters: the full IBAN is never stored
  institution   text NOT NULL DEFAULT '',
  balance       numeric(16, 2),
  balance_at    date,
  manual        boolean NOT NULL DEFAULT false,        -- typed or imported, not fed by a provider
  active        boolean NOT NULL DEFAULT true,
  created_at    timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS account_person_idx ON finance.account (person);
CREATE UNIQUE INDEX IF NOT EXISTS account_source_idx ON finance.account (connection_id, source_uid)
  WHERE connection_id IS NOT NULL AND source_uid <> '';

CREATE TABLE IF NOT EXISTS finance.transaction (
  id           bigserial PRIMARY KEY,
  account_id   text NOT NULL REFERENCES finance.account (id) ON DELETE CASCADE,
  booked_at    date NOT NULL,
  amount       numeric(16, 2) NOT NULL,                -- signed: outflows are negative
  currency     char(3) NOT NULL DEFAULT 'EUR',
  counterparty text NOT NULL DEFAULT '',
  description  text NOT NULL DEFAULT '',
  kind         text NOT NULL DEFAULT '',
  source       text NOT NULL,                          -- provider id or import:<format>
  source_uid   text NOT NULL DEFAULT '',
  fingerprint  text NOT NULL,
  category     text,                                   -- the person's own correction; NULL = the rules decide
  imported_at  timestamptz NOT NULL DEFAULT now(),
  UNIQUE (account_id, fingerprint)
);
CREATE INDEX IF NOT EXISTS transaction_account_day_idx ON finance.transaction (account_id, booked_at);

CREATE TABLE IF NOT EXISTS finance.category_rule (
  id       bigserial PRIMARY KEY,
  scope    text NOT NULL,
  pattern  text NOT NULL,
  category text NOT NULL,
  priority integer NOT NULL DEFAULT 100
);

-- model only for now (SPEC §904): the budget, goals and sharing screens come later
CREATE TABLE IF NOT EXISTS finance.envelope (
  id            bigserial PRIMARY KEY,
  scope         text NOT NULL,
  name          text NOT NULL,
  category_ids  text[] NOT NULL DEFAULT '{}',
  period        text NOT NULL DEFAULT 'month',
  target_amount numeric(16, 2) NOT NULL DEFAULT 0,
  rollover      text NOT NULL DEFAULT 'none' CHECK (rollover IN ('none', 'carry', 'cap')),
  owner_rule    text NOT NULL DEFAULT '',
  archived      boolean NOT NULL DEFAULT false
);

CREATE TABLE IF NOT EXISTS finance.envelope_period (
  envelope_id bigint NOT NULL REFERENCES finance.envelope (id) ON DELETE CASCADE,
  month       char(7) NOT NULL,
  target      numeric(16, 2) NOT NULL DEFAULT 0,
  carried_in  numeric(16, 2) NOT NULL DEFAULT 0,
  spent       numeric(16, 2) NOT NULL DEFAULT 0,
  note        text NOT NULL DEFAULT '',
  PRIMARY KEY (envelope_id, month)
);

CREATE TABLE IF NOT EXISTS finance.goal (
  id            text PRIMARY KEY,
  scope         text NOT NULL,
  person        text NOT NULL,
  name          text NOT NULL,
  kind          text NOT NULL DEFAULT 'savings',
  target_amount numeric(16, 2) NOT NULL,
  target_date   date,
  started_at    date,
  achieved      boolean NOT NULL DEFAULT false
);

CREATE TABLE IF NOT EXISTS finance.goal_account (
  goal_id    text NOT NULL REFERENCES finance.goal (id) ON DELETE CASCADE,
  account_id text NOT NULL REFERENCES finance.account (id) ON DELETE CASCADE,
  PRIMARY KEY (goal_id, account_id)
);

CREATE TABLE IF NOT EXISTS finance.recurring_item (
  id              bigserial PRIMARY KEY,
  scope           text NOT NULL,
  merchant_key    text NOT NULL,
  cadence         text NOT NULL,
  expected_amount numeric(16, 2) NOT NULL,
  next_due        date,
  confidence      numeric(4, 3),
  confirmed_by    text
);

CREATE TABLE IF NOT EXISTS finance.split_rule (
  id         bigserial PRIMARY KEY,
  scope      text NOT NULL,
  kind       text NOT NULL CHECK (kind IN ('equal', 'income-proportional', 'fixed', 'by-category')),
  params     jsonb NOT NULL DEFAULT '{}',
  valid_from date NOT NULL DEFAULT current_date
);

CREATE TABLE IF NOT EXISTS finance.settlement (
  id           bigserial PRIMARY KEY,
  from_person  text NOT NULL,
  to_person    text NOT NULL,
  amount       numeric(16, 2) NOT NULL,
  period       text NOT NULL,
  status       text NOT NULL DEFAULT 'proposed',
  evidence_ref text NOT NULL DEFAULT ''
);

-- freshness ledger: one row per account; the «frozen account» and «consent expiring» cards read it
CREATE TABLE IF NOT EXISTS finance.data_health (
  account_id         text PRIMARY KEY REFERENCES finance.account (id) ON DELETE CASCADE,
  last_data_at       date,
  last_ok_at         timestamptz,
  consent_expires_at timestamptz,
  state              text NOT NULL DEFAULT 'ok' CHECK (state IN ('ok', 'error', 'expired', 'pending')),
  note               text NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS finance.audit (
  id     bigserial PRIMARY KEY,
  actor  text NOT NULL,
  scope  text NOT NULL,
  action text NOT NULL,
  at     timestamptz NOT NULL DEFAULT now()
);

INSERT INTO finance.schema_version (version) VALUES (1) ON CONFLICT DO NOTHING;

-- what each person agreed to share with their household (SPEC §917): opt-in, totals only. Turning the consent off
-- deletes the figures. Membership of a household is operator configuration (the scope file), not stored here.
CREATE TABLE IF NOT EXISTS finance.household_share (
  person          text PRIMARY KEY,
  include_assets  boolean NOT NULL DEFAULT false,
  as_of           date,
  currency        char(3) NOT NULL DEFAULT 'EUR',
  assets          numeric(16, 2) NOT NULL DEFAULT 0,
  liabilities     numeric(16, 2) NOT NULL DEFAULT 0,
  financial       numeric(16, 2) NOT NULL DEFAULT 0,
  joint           jsonb NOT NULL DEFAULT '[]',
  updated_at      timestamptz NOT NULL DEFAULT now()
);

-- the household's shared expenses, rule, incomes and settlements (SPEC §920): one JSON document per household with an
-- optimistic version. Only what a payer chose to share is in it (day, amount, bucket, note): no movement, category or merchant
-- of anybody. The old model-only `split_rule` / `settlement` tables above are not used.
CREATE TABLE IF NOT EXISTS finance.household_split (
  household_id text PRIMARY KEY,
  doc          jsonb NOT NULL DEFAULT '{}',
  version      integer NOT NULL DEFAULT 1,
  updated_at   timestamptz NOT NULL DEFAULT now()
);
