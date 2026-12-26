-- ERI Finance native portfolio (SPEC 942, slice P3): instruments, activities, prices, FX, coverage, the market call ledger
-- and the derived valuation tables. Schema `finance`; needs schema.sql applied first (it references finance.account).
-- Idempotent: every statement is IF NOT EXISTS, safe to run at every start. Applied by the OWNER role of the schema
-- (sql/finance-native-role.sql), only when FINANCE_NATIVE_ENABLED and FINANCE_PORTFOLIO_ENABLED are both on.
-- Rollback: schema_portfolio_rollback.sql (take a dump first: activities are the only non-derived facts here).
-- Money, quantities and prices are numeric(20,8): never rounded to cents. Every row that belongs to somebody carries `person`.
-- Provider prices and FX are market data (no person) and carry person = ''; a MANUAL quote carries its owner.

CREATE SCHEMA IF NOT EXISTS finance;

CREATE TABLE IF NOT EXISTS finance.schema_version (
  version    integer PRIMARY KEY,
  applied_at timestamptz NOT NULL DEFAULT now()
);

-- the security; `listing` is what gets priced (ticker@mic, or isin:<ISIN>, or inst:<id> for a manually quoted one)
CREATE TABLE IF NOT EXISTS finance.instrument (
  id               text PRIMARY KEY,
  person           text NOT NULL,
  kind             text NOT NULL DEFAULT 'equity'
                   CHECK (kind IN ('equity', 'etf', 'fund', 'bond', 'cash_equivalent', 'crypto', 'metal', 'manual')),
  name             text NOT NULL DEFAULT '',
  currency         char(3) NOT NULL,
  isin             text NOT NULL DEFAULT '',
  ticker           text NOT NULL DEFAULT '',
  exchange_mic     text NOT NULL DEFAULT '',
  figi             text NOT NULL DEFAULT '',
  listing          text NOT NULL,
  provider_symbols jsonb NOT NULL DEFAULT '{}'::jsonb,
  asset_class      text NOT NULL DEFAULT '',
  quote_mode       text NOT NULL DEFAULT 'provider' CHECK (quote_mode IN ('provider', 'manual')),
  country          text NOT NULL DEFAULT '',
  created_at       timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS instrument_person_idx ON finance.instrument (person);

-- identifiers are aliases; exchange_mic is NOT NULL so the UNIQUE constraint really is unique (NULLs are distinct in Postgres)
CREATE TABLE IF NOT EXISTS finance.instrument_alias (
  person       text NOT NULL,
  instrument_id text NOT NULL REFERENCES finance.instrument (id) ON DELETE CASCADE,
  scheme       text NOT NULL,                      -- isin | ticker | figi | provider:<id> | wealthfolio | name
  value        text NOT NULL,
  exchange_mic text NOT NULL DEFAULT '',
  UNIQUE (person, scheme, value, exchange_mic)
);
CREATE INDEX IF NOT EXISTS instrument_alias_inst_idx ON finance.instrument_alias (instrument_id);

-- an identifier that could not be resolved, or resolved to several listings: never auto-picked, shown for a one-tap decision
CREATE TABLE IF NOT EXISTS finance.instrument_unresolved (
  person       text NOT NULL,
  scheme       text NOT NULL,
  value        text NOT NULL,
  exchange_mic text NOT NULL DEFAULT '',
  candidates   jsonb NOT NULL DEFAULT '[]'::jsonb,
  created_at   timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (person, scheme, value, exchange_mic)
);

-- the settings row of an investment account (finance.account.kind = 'investment')
CREATE TABLE IF NOT EXISTS finance.portfolio_account (
  account_id        text PRIMARY KEY REFERENCES finance.account (id) ON DELETE CASCADE,
  person            text NOT NULL,
  base_currency     char(3) NOT NULL DEFAULT 'EUR',
  cost_basis_method text NOT NULL DEFAULT 'fifo' CHECK (cost_basis_method IN ('fifo', 'average', 'lifo', 'hifo')),
  tracking          text NOT NULL DEFAULT 'activities' CHECK (tracking IN ('activities', 'holdings')),
  cash_managed      boolean NOT NULL DEFAULT true,
  tax_wrapper       text NOT NULL DEFAULT '',
  opened_on         date,
  dirty_from        date,                           -- recompute watermark: derived rows from this day are stale
  updated_at        timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS portfolio_account_person_idx ON finance.portfolio_account (person);

-- the ledger: append-only facts; a correction is a new row with `supersedes`
CREATE TABLE IF NOT EXISTS finance.activity (
  id           text PRIMARY KEY,
  person       text NOT NULL,
  account_id   text NOT NULL REFERENCES finance.account (id) ON DELETE CASCADE,
  day          date NOT NULL,
  seq          integer NOT NULL DEFAULT 0,
  type         text NOT NULL CHECK (type IN ('BUY', 'SELL', 'DIVIDEND', 'INTEREST', 'FEE', 'TAX', 'SPLIT', 'TRANSFER_IN',
                                              'TRANSFER_OUT', 'DEPOSIT', 'WITHDRAWAL', 'CONVERSION', 'CREDIT', 'ADJUSTMENT')),
  instrument_id text,
  quantity     numeric(20, 8) NOT NULL DEFAULT 0,
  unit_price   numeric(20, 8) NOT NULL DEFAULT 0,
  amount       numeric(20, 8) NOT NULL DEFAULT 0,
  fee          numeric(20, 8) NOT NULL DEFAULT 0,
  tax          numeric(20, 8) NOT NULL DEFAULT 0,
  currency     char(3) NOT NULL DEFAULT 'EUR',
  fx_rate      numeric(24, 12),
  flow         text NOT NULL DEFAULT 'external' CHECK (flow IN ('external', 'internal')),
  pair_id      text,
  split_ratio  numeric(20, 8),
  subtype      text,
  note         text NOT NULL DEFAULT '',
  source       text NOT NULL DEFAULT '',
  fingerprint  text NOT NULL,
  supersedes   text,
  voided_at    timestamptz,
  created_by   text NOT NULL DEFAULT '',
  created_at   timestamptz NOT NULL DEFAULT now(),
  UNIQUE (account_id, fingerprint)
);
CREATE INDEX IF NOT EXISTS activity_account_day_idx ON finance.activity (account_id, day, seq);
CREATE INDEX IF NOT EXISTS activity_person_inst_idx ON finance.activity (person, instrument_id, day);

-- a corporate split known to the person or to a provider (the split history behind the unadjusted price rule)
CREATE TABLE IF NOT EXISTS finance.split_event (
  person        text NOT NULL,
  instrument_id text NOT NULL,
  day           date NOT NULL,
  ratio         numeric(20, 8) NOT NULL CHECK (ratio > 0),
  source        text NOT NULL DEFAULT 'manual',
  PRIMARY KEY (person, instrument_id, day)
);

-- closes, as received (the `adjusted` flag and `fetched_at` are kept: the engine reads unadjusted prices back at read time)
CREATE TABLE IF NOT EXISTS finance.price (
  person     text NOT NULL DEFAULT '',            -- '' = market data shared by everybody; manual quotes carry their owner
  listing    text NOT NULL,
  day        date NOT NULL,
  close      numeric(20, 8) NOT NULL CHECK (close > 0),
  currency   text NOT NULL,                       -- text: «GBp» (pence) must survive
  adjusted   boolean NOT NULL DEFAULT false,
  source     text NOT NULL,
  kind       text NOT NULL DEFAULT 'provider' CHECK (kind IN ('provider', 'manual', 'derived')),
  suspect    boolean NOT NULL DEFAULT false,      -- moved more than the installer threshold in one day: kept, flagged
  fetched_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (person, listing, day, source)
);
CREATE INDEX IF NOT EXISTS price_listing_day_idx ON finance.price (listing, day DESC);

CREATE TABLE IF NOT EXISTS finance.fx_rate (
  person     text NOT NULL DEFAULT '',
  base       char(3) NOT NULL,
  quote      char(3) NOT NULL,
  day        date NOT NULL,
  rate       numeric(24, 12) NOT NULL CHECK (rate > 0),
  source     text NOT NULL,
  fetched_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (person, base, quote, day, source)
);
CREATE INDEX IF NOT EXISTS fx_rate_pair_day_idx ON finance.fx_rate (base, quote, day DESC);

-- what has already been asked (including «no data for this range»): a range held is never requested again
CREATE TABLE IF NOT EXISTS finance.price_coverage (
  key        text NOT NULL,                       -- a listing, or fx:<BASE><QUOTE>
  from_day   date NOT NULL,
  to_day     date NOT NULL,
  source     text NOT NULL DEFAULT '',
  status     text NOT NULL DEFAULT 'ok' CHECK (status IN ('ok', 'no_data')),
  checked_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (key, from_day, to_day)
);

-- the market call budget (SPEC 942.5): counts, days and statuses only; never a URL, a symbol, an amount or a key
CREATE TABLE IF NOT EXISTS finance.market_call (
  provider text NOT NULL,
  day      date NOT NULL,
  n        integer NOT NULL DEFAULT 0 CHECK (n >= 0),
  PRIMARY KEY (provider, day)
);
CREATE TABLE IF NOT EXISTS finance.market_call_status (
  provider text NOT NULL,
  day      date NOT NULL,
  status   text NOT NULL,
  n        integer NOT NULL DEFAULT 0,
  PRIMARY KEY (provider, day, status)
);
CREATE TABLE IF NOT EXISTS finance.market_block (
  provider text PRIMARY KEY,
  until    timestamptz NOT NULL,
  reason   text NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS finance.market_setting (
  scope text NOT NULL,                            -- priority | enabled | kind | instrument
  key   text NOT NULL,
  value text NOT NULL,
  PRIMARY KEY (scope, key)
);

-- DERIVED (942.3.4): written by the engine, never by hand; dropping them and recomputing gives identical rows
CREATE TABLE IF NOT EXISTS finance.lot (
  account_id        text NOT NULL REFERENCES finance.account (id) ON DELETE CASCADE,
  id                text NOT NULL,
  instrument_id     text NOT NULL,
  opened_on         date NOT NULL,
  quantity_open     numeric(20, 8) NOT NULL,
  quantity_initial  numeric(20, 8) NOT NULL,
  unit_cost         numeric(28, 12) NOT NULL,
  cost_total        numeric(28, 12) NOT NULL,
  cost_total_base   numeric(28, 12),
  fee_capitalised   numeric(28, 12) NOT NULL DEFAULT 0,
  side              text NOT NULL CHECK (side IN ('long', 'short')),
  origin_activity_id text NOT NULL,
  currency          text NOT NULL,
  fx_open           numeric(24, 12),
  PRIMARY KEY (account_id, id)
);
CREATE INDEX IF NOT EXISTS lot_open_idx ON finance.lot (account_id, instrument_id, opened_on) WHERE quantity_open <> 0;

CREATE TABLE IF NOT EXISTS finance.disposal (
  account_id          text NOT NULL REFERENCES finance.account (id) ON DELETE CASCADE,
  id                  text NOT NULL,
  lot_id              text NOT NULL,
  activity_id         text NOT NULL,
  instrument_id       text NOT NULL,
  day                 date NOT NULL,
  kind                text NOT NULL,
  quantity            numeric(20, 8) NOT NULL,
  cost_relieved       numeric(28, 12) NOT NULL,
  cost_relieved_base  numeric(28, 12),
  proceeds            numeric(28, 12) NOT NULL,
  proceeds_base       numeric(28, 12),
  realised            numeric(28, 12) NOT NULL,
  realised_base       numeric(28, 12),
  realised_alt        numeric(28, 12) NOT NULL DEFAULT 0,
  realised_alt_base   numeric(28, 12),
  currency            text NOT NULL,
  opened_on           date,
  side                text NOT NULL DEFAULT 'long',
  PRIMARY KEY (account_id, id)
);
CREATE INDEX IF NOT EXISTS disposal_account_day_idx ON finance.disposal (account_id, day);

CREATE TABLE IF NOT EXISTS finance.position_day (
  account_id      text NOT NULL REFERENCES finance.account (id) ON DELETE CASCADE,
  day             date NOT NULL,
  instrument_id   text NOT NULL,
  quantity        numeric(20, 8) NOT NULL,
  cost_total      numeric(28, 12) NOT NULL,
  cost_total_base numeric(28, 12),
  currency        text NOT NULL,
  value           numeric(28, 12),
  value_base      numeric(28, 12),
  value_status    text NOT NULL,
  price           numeric(20, 8),
  price_as_of     date,
  flags           text NOT NULL DEFAULT '',
  PRIMARY KEY (account_id, day, instrument_id)
);

CREATE TABLE IF NOT EXISTS finance.snapshot_day (
  account_id       text NOT NULL REFERENCES finance.account (id) ON DELETE CASCADE,
  day              date NOT NULL,
  cash             jsonb NOT NULL DEFAULT '{}'::jsonb,
  cash_value       numeric(28, 12) NOT NULL,
  positions_value  numeric(28, 12) NOT NULL,
  total_value      numeric(28, 12) NOT NULL,
  net_contribution numeric(28, 12) NOT NULL,
  flow             numeric(28, 12) NOT NULL,
  status           text NOT NULL,
  excluded         integer NOT NULL DEFAULT 0,
  flags            text NOT NULL DEFAULT '',
  PRIMARY KEY (account_id, day)
);

INSERT INTO finance.schema_version (version) VALUES (942) ON CONFLICT DO NOTHING;
