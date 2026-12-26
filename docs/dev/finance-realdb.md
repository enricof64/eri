# ERI Finance tests on a real Postgres and end to end

Two lanes beyond the unit suite (`integrations/portfolio-tracker/server/tests`, which answers every `cursor.execute` with a double):

| Lane | Where | What it proves |
|---|---|---|
| `finance_realdb` | `tests-realdb/test_finance_real.py`, fixtures in `tests-realdb/finance_harness.py`, CI job `realdb.yml` | the schema of every finance module applies twice as a **non-superuser** owner; the native store's round trip, fingerprint de-duplication and per-person isolation; a superuser role is refused; the raw ledger (encrypted append, same row twice = one record, same row for another person = another record, append-only triggers); the call ledger's atomic reservation; the read audit (own rows, retention); the scheduled sync's status tables and lock (skipped while that module is absent); the view routes over the real store with two people, including the household's "never zero" rule |
| end to end | `brain-assist/tests/test_finance_e2e.py`, runs with the brain-assist suite | brain-assist `/v1/finance/view/*` -> the real finance app (ASGI, in memory) with the broker's **signed identity** verified against brain-assist's own JWKS: two people isolated, household privacy, the request allowlist and query-key filter, a replayed or forged identity refused, a wrong audience refused, the read audit names the signed person |

Run the first locally: `pip install -r tests-realdb/requirements.lock` then `python -m pytest tests-realdb -m finance_realdb -q`
(a throw-away Postgres comes from `pgserver`, or point `ERI_TEST_PG_DSN` at a scratch server; without either the tests are skipped).
