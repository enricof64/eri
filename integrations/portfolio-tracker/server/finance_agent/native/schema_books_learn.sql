-- ERI Finance books, learning from the person's own categories (docs/operate/finance-learn.md): the audit of categories the machine applied
-- by itself (only with FINANCE_BOOKS_LEARN_AUTO). One row per movement; the person's own category stays in finance.category_override, this
-- table only remembers that a given override was applied automatically so it can be reviewed, confirmed or undone. No description, no
-- amount, no merchant name: a movement is named by the 12-hex id the screens show. Additive and idempotent. Rollback: schema_books_learn_rollback.sql.

CREATE SCHEMA IF NOT EXISTS finance;

CREATE TABLE IF NOT EXISTS finance.schema_version (
  version    integer PRIMARY KEY,
  applied_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS finance.category_auto (
  person     text NOT NULL,
  tx_id      text NOT NULL,
  category   text NOT NULL,
  confidence numeric(4, 3) NOT NULL,
  reason     text NOT NULL DEFAULT '' CHECK (char_length(reason) <= 200),
  state      text NOT NULL DEFAULT 'applied' CHECK (state IN ('applied', 'confirmed', 'undone')),
  applied_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (person, tx_id)
);
CREATE INDEX IF NOT EXISTS category_auto_state_idx ON finance.category_auto (person, state);

INSERT INTO finance.schema_version (version) VALUES (974) ON CONFLICT DO NOTHING;
