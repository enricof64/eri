-- ERI Finance per-person data source (SPEC §937, building on §924): which source answers a person, wrapper or native.
-- Applied by SettingStore.ensure_schema() with the OWNER role of schema `finance`. Idempotent: every statement is IF NOT EXISTS.
-- Rollback: schema_setting_rollback.sql. Holds no amount, no name, no secret: a person id and two words.

CREATE SCHEMA IF NOT EXISTS finance;

CREATE TABLE IF NOT EXISTS finance.person_setting (
  person          text PRIMARY KEY,
  source          text NOT NULL CHECK (source IN ('wrapper', 'native')),
  previous_source text CHECK (previous_source IN ('wrapper', 'native')),
  state           text NOT NULL DEFAULT 'active' CHECK (state IN ('active', 'preparing', 'failed')),
  chosen_at       timestamptz NOT NULL DEFAULT now(),
  note            text NOT NULL DEFAULT ''
);
