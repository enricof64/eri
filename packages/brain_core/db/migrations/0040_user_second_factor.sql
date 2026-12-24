-- 0040_user_second_factor.sql
--
-- The ERI-held second factor (docs/dev/auth-second-factor.md): one row per person who started enrolment.
--
-- * A NEW table only: no existing table or column changes, nothing is backfilled, nobody is enrolled by this migration and no
--   policy is switched on (the policy lives in brain_settings key `auth_2fa` and defaults to `off`), so nobody is locked out.
-- * `state` holds the sealed TOTP secret (connector_crypto, AAD bound to the person), the last accepted counter, the salted
--   hashes of the unused recovery codes, the failure list and the lock. Never a clear secret.
-- * IDEMPOTENT (IF NOT EXISTS). REVERSIBLE: ../rollback/0040_user_second_factor.sql.

CREATE TABLE IF NOT EXISTS user_second_factor (
    user_id    text PRIMARY KEY,
    state      jsonb NOT NULL DEFAULT '{}'::jsonb,
    updated_at timestamptz NOT NULL DEFAULT now()
);
