-- ERI Finance books, slice B (docs/dev/eri-finance-settings.md section 3.3): the category TREE (a layer over the category names that
-- rules, overrides and merchant profiles already use) and the audit of classification runs. Additive and idempotent. No existing table
-- is altered. Rollback: schema_books_b_rollback.sql. Nothing here holds a description, an amount or a merchant name: a movement is
-- named by the 12-hex id the screens show; a category name is the person's own label.

CREATE SCHEMA IF NOT EXISTS finance;

CREATE TABLE IF NOT EXISTS finance.schema_version (
  version    integer PRIMARY KEY,
  applied_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS finance.category (
  person     text NOT NULL,
  name       text NOT NULL,
  parent     text,
  kind       text NOT NULL DEFAULT 'expense' CHECK (kind IN ('expense', 'income')),
  position   integer NOT NULL DEFAULT 0,
  archived   boolean NOT NULL DEFAULT false,
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (person, name),
  CHECK (parent IS NULL OR parent <> name)
);
CREATE UNIQUE INDEX IF NOT EXISTS category_name_ci ON finance.category (person, lower(name));
CREATE INDEX IF NOT EXISTS category_parent_idx ON finance.category (person, parent);

CREATE TABLE IF NOT EXISTS finance.classification_run (
  id          bigserial PRIMARY KEY,
  person      text NOT NULL,
  at          timestamptz NOT NULL DEFAULT now(),
  engine      text NOT NULL,
  days        integer NOT NULL,
  examined    integer NOT NULL DEFAULT 0,
  matched     integer NOT NULL DEFAULT 0,
  suggested   integer NOT NULL DEFAULT 0,
  model_calls integer NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS classification_run_person_idx ON finance.classification_run (person, id DESC);

-- the LAST application of a rule to a movement (replaced by the next run)
CREATE TABLE IF NOT EXISTS finance.rule_match (
  person   text NOT NULL,
  tx_id    text NOT NULL,
  rule_id  bigint NOT NULL,
  category text NOT NULL,
  run_id   bigint NOT NULL,
  PRIMARY KEY (person, tx_id)
);
CREATE INDEX IF NOT EXISTS rule_match_rule_idx ON finance.rule_match (person, rule_id);

INSERT INTO finance.schema_version (version) VALUES (971) ON CONFLICT DO NOTHING;
