-- ERI Finance books, slice C (docs/dev/eri-finance-settings.md section 3.4): how the spending of a joint account is attributed, two kinds:
--  * agreed: a BILATERAL split between the Brain holders of the account (SPEC 920 spirit): proposed by one, accepted by every other holder, visible to
--    all its parties as the agreed percentage; a change is a NEW proposal and the old value holds until it is accepted (the state machine of the
--    shared-ownership design); finance.attribution_agreement;
--  * private: the author's OWN percentage when the counterpart is NOT a Brain user (external): no consent flow, nothing ever sent or shown to anybody
--    else; finance.attribution_param.
-- Both are dated rows with history. Additive and idempotent. No existing table is altered. Rollback: schema_books_c_rollback.sql.

CREATE SCHEMA IF NOT EXISTS finance;

CREATE TABLE IF NOT EXISTS finance.schema_version (
  version    integer PRIMARY KEY,
  applied_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS finance.attribution_param (
  id            bigserial PRIMARY KEY,
  kind          text NOT NULL DEFAULT 'private' CHECK (kind = 'private'),
  person        text NOT NULL,
  account_id    text NOT NULL,
  category      text NOT NULL DEFAULT '',          -- '' = every category of the account
  percent       numeric(7, 4) NOT NULL CHECK (percent >= 0 AND percent <= 100),         -- whole basis points (two decimals) are enforced by the ops
  valid_from    date NOT NULL,
  valid_to      date,                              -- exclusive end; NULL = open
  set_at        timestamptz NOT NULL DEFAULT now(),
  superseded_by bigint,
  CHECK (valid_to IS NULL OR valid_to >= valid_from)
);
CREATE INDEX IF NOT EXISTS attribution_param_person_idx ON finance.attribution_param (person, account_id);
-- one OPEN row per (person, account, category): two concurrent changes cannot both stay open
CREATE UNIQUE INDEX IF NOT EXISTS attribution_param_open ON finance.attribution_param (person, account_id, category) WHERE valid_to IS NULL;

CREATE TABLE IF NOT EXISTS finance.attribution_agreement (
  id            bigserial PRIMARY KEY,
  kind          text NOT NULL DEFAULT 'agreed' CHECK (kind = 'agreed'),
  account_id    text NOT NULL,
  category      text NOT NULL DEFAULT '',
  parts         jsonb NOT NULL,                        -- {person: basis points}; the Brain holders, the rest (if any) belongs to an external holder
  proposed_by   text NOT NULL,
  state         text NOT NULL CHECK (state IN ('proposed', 'accepted', 'declined', 'revoked', 'superseded')),
  accepted_by   text[] NOT NULL DEFAULT '{}',          -- the proposer is in it from the start
  valid_from    date NOT NULL,
  valid_to      date,                                  -- exclusive end; NULL = open
  supersedes    bigint,
  created_at    timestamptz NOT NULL DEFAULT now(),
  decided_at    timestamptz NOT NULL DEFAULT now(),
  CHECK (valid_to IS NULL OR valid_to >= valid_from)
);
CREATE INDEX IF NOT EXISTS attribution_agreement_key_idx ON finance.attribution_agreement (account_id, category, state);
CREATE INDEX IF NOT EXISTS attribution_agreement_parts_idx ON finance.attribution_agreement USING gin (parts);
-- at most one OPEN accepted agreement and one pending proposal per account and category
CREATE UNIQUE INDEX IF NOT EXISTS attribution_agreement_open ON finance.attribution_agreement (account_id, category) WHERE state = 'accepted' AND valid_to IS NULL;
CREATE UNIQUE INDEX IF NOT EXISTS attribution_agreement_pending ON finance.attribution_agreement (account_id, category) WHERE state = 'proposed';

INSERT INTO finance.schema_version (version) VALUES (972) ON CONFLICT DO NOTHING;
