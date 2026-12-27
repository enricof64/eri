# Developer knobs

Environment variables that only tests, benchmarks and developer tooling read. They are **not**
deployment settings: never put them in `.env`, and they are left out of the
generated environment reference (`.env.full`, [how](../operate/configuration.md#complete-variable-list-generated)) (class E of
`scripts/env-audit.py`).

| Variable(s) | What it does | Where |
|---|---|---|
| `REGEN_GOLDEN`, `UPDATE_GOLDEN`, `UPDATE_PROMPTS`, `UPDATE_SNAPSHOTS`, `UPDATE_ROUTES` | rewrite golden files, prompt snapshots or the settings route table instead of comparing | brain-assist, dashboard and python-tool tests ([testing and CI](testing-and-ci.md)) |
| `BENCH_*` (`BENCH_MODEL`, `BENCH_LITELLM_BASE`, `BENCH_EMBED_BASE`, `BENCH_OUT`, `BENCH_SLOTS_URL`, ...) | endpoints, models and output paths of the memory-retrieval and DAG benchmarks | `eri-brain-api/tests/bench/`, `brain-assist/tests/bench_dag/` (SPEC §265) |
| `RAG_TEST_PG_DSN` | opt-in database for the eri-rag-api integration tests | `eri-rag-api/test_documents_*.py` |
| `DOCKER_PROXY_IT`, `DOCKER_PROXY_IT_IMAGE` | opt-in integration test of the Docker proxy and the image it uses | `code-docker-proxy/tests/` |
| `MAIL_FAKE_*` | behaviour of the fake himalaya used by the mail tests | `brain-assist/tests/fake_himalaya.py` |
| `DRAIN_MARKER`, `ASSIST_TEST_LANG` | markers of the graceful-restart and language tests | `brain-assist/tests/` |
| `GIT_CEILING_DIRECTORIES` | Git's own variable, set by the eri-pi tests so a test repository does not discover the real one | `apps/eri-cli/core/test/` |

## Names chosen by the operator

A few variables have no fixed name; the pattern is what is documented (see the families table in
the families table of the generated environment reference, [how to generate it](../operate/configuration.md#complete-variable-list-generated)):

- `WA_TOKEN_<ID>`: the variable named by `token_env` of a person or group in the WhatsApp channels
  config ([pairing guide](../brain-assist/whatsapp-pairing.md)).
- `MAIL_PW_<BOX>`: the variable a himalaya mailbox config reads with `auth.cmd = "printenv MAIL_PW_<BOX>"`.
- `PUSH_ROUTE_SECRET_<ROUTE>`: the secret of one push route (`PUSH_ROUTE_SECRET_PUSH_<PERSON>`, `PUSH_ROUTE_SECRET_INFRA`, `PUSH_ROUTE_SECRET_SHARE_EVENTS`, `PUSH_ROUTE_SECRET_FINANCE_NOTIFY`).
- Fake keys named in a test's model registry (for example an `api_key_env`) are fixtures, not variables.
