# Testing and CI

## The one rule

**Tests run with no network, no database, no containers and no real data.**

- External HTTP is stubbed at the module boundary with `httpx.MockTransport`.
- Databases are doubles, or SQLite in a temporary directory.
- People are fictional: `alice`, `bob`, or the fixture users already in a
  suite.
- Hosts are fake (`http://mem0`, `http://wealthfolio.test`).

If a test needs a live service to pass, it is testing the service, not the
code. A suite runs in seconds, anywhere, on Python 3.14.

**Before you push: `scripts/precheck.sh`** runs only the checks your diff against
`origin/main` can turn red (`--fast` for the seconds-long ones, `--all` for everything),
offline. See [ci-policy.md](ci-policy.md#before-you-push-scriptsprechecksh).

## Suites and how to run them

| Suite | Command (from the repo root) | Doubles live in |
|---|---|---|
| `packages/brain_core` | `cd packages && python -m pytest brain_core -q` | each `test_*.py` |
| Repo-level (`shared/`, cross-service rules) | `cd tests && PYTHONPATH=$PWD/../shared python -m pytest . -q` | the tests pull functions out of servers by AST |
| Hermes plugin (optional add-on) | `cd integrations/hermes && python -m pytest tests -q` | stdlib + pytest only; HTTP client and LLM are doubles |
| Ingest pipeline | `cd eri-brain-ingest && python -m pytest . -q` | `test_ingest*.py`: an `httpx` that raises, a fake WebDAV, a `psycopg2` that answers by reading the SQL |
| RAG search | `cd eri-rag-api && python -m pytest . -q` | `test_search.py` |
| eri-brain-api (multi-user isolation matrix) | `cd eri-brain-api && python -m pytest tests -q` | `tests/conftest.py`: mem0, psycopg2 and the user registry are doubles |
| brain-assist | `cd brain-assist && python -m pytest tests -q` | `tests/conftest.py` `Fake` (routes, LLM replies, tokens), `tests/fake_*.py` |
| code-runner | `cd code-runner && python -m pytest tests -q` | real `git` on temporary repos, a fake engine and egress |
| code-docker-proxy | `cd code-docker-proxy && python -m pytest tests -q` | a fake daemon on a unix socket; `DOCKER_PROXY_IT=1` enables a dev-only real-dockerd test |
| chef / finance / health agents | `cd <x>-agent && python -m pytest tests -q` | `tests/conftest.py`: upstream fakes behind `MockTransport` |
| noop-bridge, browser-agent, matrix-login-proxy, attachment-gate, docs-index, eri-capture (`integrations/eri-capture`) | `cd <dir> && python -m pytest tests -q` | upstream fakes behind `MockTransport`; a fake clamd for attachment-gate |
| MCP servers and the core image | `cd eri-brain-mcp && python -m pytest tests -q` (same for `eri-coding-mcp`, `eri-mcp`, `eri-core`) | tool-name snapshots, a fake supervisor child |
| eri-pi (TypeScript) | `cd apps/eri-cli && npm ci && npm run lint && npm run build && npm test` | a fake OpenAI endpoint on loopback |
| Settings smoke | `eri-brain-dashboard/tests/smoke/settings_smoke.py`, see [settings-smoke.md](settings-smoke.md) | fixtures, headless Chromium |
| Dashboard | `node --test eri-brain-dashboard/tests/*.test.mjs` | pure modules, fictional data |
| wa-bridge (Go) | `cd wa-bridge && gofmt -l . && go vet ./... && go test ./... -count=1` | a fake WhatsApp, a local ntfy |
| Android | see [android.md](android.md) | Ktor `MockEngine`, fakes |

The test dependencies are `.github/requirements-ci.txt` (pytest, fastapi,
httpx, fastmcp, cryptography), installed from its hashed lock
`.github/requirements-ci.lock` (regenerate with
`scripts/lock-requirements.sh .github` after editing the `.txt`). The lint configuration is `.github/ruff.toml`.
It selects only rules that catch real bugs (undefined names, wrong
comparisons, broken format strings), not style. Its version is pinned
(`ruff==0.14.2`) so that a ruff release cannot turn an untouched PR red.

## Writing a test

- Put it **next to the code**, in `<service>/tests/test_<feature>.py`, using
  that suite's `conftest.py`.
- **Two people at least.** For every endpoint or tool that touches personal
  data, assert that a second person:
  - is refused, or sees only their own data;
  - never causes the first person's credentials to be used.

  `eri-brain-api/tests` holds the isolation matrix, and the agents'
  `test_identity.py` files walk every operation.
- **Assert on what the model receives.** For tools, check the returned text
  and that it stays under the clip limit. For endpoints, check the status and
  the error code.
- **Test the refusals.** Cover a missing identity, a wrong `aud`, a spoofed
  header, a URL outside the allowlist, and a write without confirmation.
- **Secrets in tests** are obviously fake (`tok-alice`, `sk-FAKE…`). gitleaks
  scans the test files too.
- **Language.** The brain-assist suite runs on the product default, **English**:
  `tests/conftest.py` removes `ASSIST_LANG` and `CHAT_HISTORY_LANG` before every test, so
  a test sees what a new user sees. A test that checks Italian on purpose says so with
  `@pytest.mark.lang("it")` (or `pytestmark = pytest.mark.lang("it")` for a file); the fixture
  sets and restores `ASSIST_LANG` (`assist.lang.default_lang()` reads it on every call, no
  cache). Constants computed at import (`assist.prompt.LANGUAGE`) do not follow the marker:
  that is what the CI step "percorso italiano" is for, it runs
  `tests/test_lang_it_sanity.py` with `ASSIST_TEST_LANG=it` (the whole process on Italian,
  from import on). Keep that file small: user texts, system prompt, briefing, notifications.
  Prefer asserting on keys and structure; when a test must read a text, read the English one.
  Golden files (`tests/golden_personal_*.json`) are English; regenerate with `REGEN_GOLDEN=1`.
- **Time limit.** `pytest.ini` at the repo root gives every Python suite `timeout = 120`
  with `timeout_method = thread` (`pytest-timeout`, pinned in `.github/requirements-ci.lock`):
  a test that waits for ever fails after two minutes instead of holding the job until the
  45-minute limit. A test that is really slow says so with `@pytest.mark.timeout(300)`.
  Never wait without a bound in a test (`ws.receive_text()` on a frame that may not come).
- **A new suite** needs a step in `.github/workflows/tests.yml` (job `test`)
  with its own `working-directory`. A suite that is not in CI stops being run.

## What CI does

The workflows are in `.github/workflows/`:

| Workflow | When | What |
|---|---|---|
| `pr.yml` | every PR to `main` | the fast gates (`checks.yml`) first; then, only if they are green, `tests.yml`, `images.yml` and the touched Android apps (`_android-app.yml`); then **"Checks result"**, the single required status check (a job skipped because a gate failed counts as red). A new push cancels the previous run. **Heavy jobs (tests, images, Android) run on every non-draft PR (a draft runs the light gates only; the label `ci:full` is a no-op)**; see [ci-policy.md](ci-policy.md). |
| `checks.yml` | called by pr/publish | the fast gates, ONE job (`piano`, shown as «Gates») with one checkout and these steps, each reporting even if an earlier one failed: the plan (does code need checking? already green on the PR?), gitleaks (full history), licences, pinned versions, the SPEC folder (`scripts/spec-sections.py`: duplicate numbers, file name = heading number, conflict markers, relative links, `SPEC.md` kept short); then `lint` (ruff, i18n-lint, ui-lint, dashboard tests) when needed. |
| `tests.yml` | called by pr/publish, after `checks.yml` | `test` (Python 3.14), `test-eri-pi` and `test-go`, when needed |
| `images.yml` | called by pr/publish | builds or promotes the Docker images of the touched services only |
| `privacy.yml` | every PR; push to `main` and tags only | privacy-guard on the commits the push adds. One trigger per case: a branch push is NOT scanned separately from its PR. A new push to a PR cancels the superseded scan; on main and tags nothing is cancelled. |
| `publish.yml` | push to `main`, tags `v*`, manual | re-runs the checks (skipped if the same tree was already green on the PR), publishes images |
| `android-release.yml`, `android-promote.yml`, `ios-testflight.yml`, `desktop-release.yml`, `install-smoke.yml`, `migrations.yml`, `realdb.yml` (the core SQL on a real Postgres, `tests-realdb/`), `providers.yml`, `dependency-audit.yml`, `renovate.yml`, `ios-build.yml`, `ios-compile-linux.yml` | manual, tag or own paths (a few, such as `install-smoke.yml` and `ios-compile-linux.yml`, also run on every non-draft PR touching their paths) | releases and specialised checks; see [android.md](android.md), [ios-build-ci.md](ios-build-ci.md) and the header comment of each file |
| `_android-app.yml` | PRs (from `pr.yml`) and push to `main` (from `android-apk.yml`): all touched apps in one job. The other `android-*-apk.yml` are manual only | Android tests, lint, APK. Apps, tasks and path filters: `.github/android-apps.json` |

### Selective runs ("build once, on the PR")

- **Lint and tests are skipped** when a PR touches only inert paths: `docs/`,
  `*.md`, Dockerfiles, compose files, `.env.example`, the Android, iOS and desktop apps
  (except the few files there that a test reads: step `letti` in `checks.yml`, SPEC §702), and some
  workflow files. A docs-only PR costs about two minutes, and gitleaks still
  runs.
- **Images.** The catalogue `.github/images.json` (read by `images.yml`) maps each service to the paths
  its Dockerfile `COPY`s. Only services whose paths changed are built.
  - A PR from a branch of the same repo pushes `ghcr.io/<owner>/eri/<service>:pr-<N>`
    and `:sha-<head>`.
  - A PR from a fork builds without pushing.
- **On merge**, if a service's paths are identical between the PR head and
  `main`, the PR image is **retagged** as `sha-<main>` and `latest` without
  rebuilding. Anything else is rebuilt. Tags `v*` and manual runs rebuild
  everything.
- Tags in short: `pr-<N>` and `sha-<7>` on a PR; `sha-<7>` and `latest` on a push to
  `main`; `X.Y.Z`, `X.Y` and `X` on a `vX.Y.Z` tag (a tag build never moves `latest`
  in the current `images.yml`). `sha-<7>` is the only immutable one. After a
  merge, only the touched services get the new `sha-` tag. Pin deployments with
  `SB_TAG`.

The shared logic is in `.github/actions/build-una-volta` and
`.github/scripts/build-una-volta.sh`.

### When you add or change a service

- **A new Dockerfile `COPY`** must be added to that service's `percorsi` in
  `.github/images.json`; otherwise a change there will not rebuild the image. Build
  context is always the repo root:
  `docker build -f <service>/Dockerfile .`.
- **A new service** needs:
  - an entry in `.github/images.json`;
  - a `docker-compose.yml` service, with `image:` and `build:`;
  - a `tests.yml` test step;
  - `.env.example` entries.
- **A new top-level directory** of inert files that tests do not read: add it
  to the exclusions in `checks.yml` `piano` if you want PRs touching only that
  directory to skip the tests. The default is to run them, and that is the
  safe side.

### Runners

Every job reads `runs-on` from the repository variable `CI_RUNNER`, a JSON
label list (the test jobs of `tests.yml` read `CI_RUNNER_TESTS` first, then
`CI_RUNNER`). When it is unset, jobs run on `ubuntu-24.04`.

**Fork guard.** Repository variables are visible to pull requests from forks, so
every `runs-on` is wrapped: for a `pull_request` whose head repository is not
this one the label falls back to `ubuntu-24.04` (GitHub-hosted, no secrets, read
token), whatever `CI_RUNNER` says. Same-repo PRs, push, tags, schedule and
dispatch are unchanged. `pull_request_target` is forbidden. The gate
`.github/scripts/runner-guard-check.py` (job «Gates») fails on a `runs-on` that
reads a variable without the guard, on a literal `self-hosted` label, and on
`pull_request_target`; copy the expression from any existing job when adding
one. `images-arm64.yml` (`ARM64_RUNNER`) has no PR trigger and is exempt.

**Public repository (it is public since the switch): the real model.** A fork PR does enter CI: the light checks
run on it (after the approval GitHub asks for, see below), on GitHub-hosted
runners, with a read-only token and no secrets. The heavy part runs on it too (GitHub-hosted runner, read-only token, no secrets, after the same approval). The runner-label
guard above is **not** the protection to rely on: the protection is that, at the switch to public, `CI_RUNNER`, `CI_RUNNER_TESTS` and `ARM64_RUNNER`
are deleted (or set to `ubuntu-24.04`) and the self-hosted runners are deregistered, so no workflow, whoever triggers it, can
land on a home machine. The guard only keeps a fork PR off a self-hosted label
while the runners still exist. Same for the secrets: the Android release key lives in the `release`
environment and the iOS signing material in `testflight-build`, behind the approval gates `release` and `testflight`
(required reviewer), and the approval of workflow runs from outside collaborators is switched on. The
owner's steps are in [`go-public-checklist.md`](go-public-checklist.md).

### Reading a red run

Each failing job writes a summary that says what broke and the exact local
command to reproduce it. The usual causes:

- **Red only in CI, on Python 3.14.** CI runs one version, 3.14, the same as
  the production images; a deprecation that your older local Python hides is a
  real failure.
- **Green locally, red in CI.** Either a dependency missing from
  `requirements-ci.txt` (and its `.lock`), or an absolute path that exists only
  on your machine.
- **«Pinned versions» red.** Something can float: a base image without
  digest, a `pip`/`npm` install without an exact version, an action by tag, a
  `:latest`, or a `requirements.lock` that no longer satisfies its
  `requirements.txt`. The annotation says which and how; the guide is
  [pinning.md](pinning.md).
- **gitleaks red.** Read the log first.
  - If it lists file, line and rule, it is a real finding. **Rotate the
    secret**, then move the value to an env var.
  - A false positive gets `# gitleaks:allow` on the line, or an entry (file
    AND value) in the allowlist of `.gitleaks.toml`.
  - A `403` means the action itself failed: the caller is missing
    `pull-requests: read`.
- **ui-lint red.** A ratchet count went up. Fix the new occurrence; do not
  raise the baseline.

## Ratchets and contract tests (code-quality audit, 2026-12-04)

These tests only let a number move in the good direction, or pin a surface other code depends on:

| Test | What it pins | If it fails |
|---|---|---|
| `tests/test_import_cycles.py` | the module-level import cycles of `assist`, `brain_core`, `code_runner` (number, largest, modules in cycles; measured by `scripts/import_graph.py`). `assist` has none | a new top-level import closed a cycle: import lazily inside the function, or move the shared symbol to a leaf module. If you removed a cycle, lower `BASELINE` |
| `tests/test_reasoning_content_ratchet.py` | no new `content or reasoning_content` fallback; the thought of a thinking model is never an answer | use `brain_core.llm_text.completion_text(message)` |
| `brain-assist/tests/test_api_routes_snapshot.py` | `METHOD path` of every route in the OpenAPI document (`tests/api_routes.snapshot.txt`) | a route disappeared or was renamed: update the clients (Kotlin, Swift, web), then `UPDATE_ROUTE_SNAPSHOT=1 python -m pytest tests/test_api_routes_snapshot.py`. New routes never fail the test |
| `eri-brain-mcp/tests`, `eri-coding-mcp/tests` (`tool_names.snapshot.txt`), `eri-mcp/tests` (both servers in one process: listeners, auth per listener, tools per `ERI_MODULES`) | the names of the MCP tools, a description and an object schema for each | `UPDATE_TOOL_SNAPSHOT=1 python -m pytest tests` after a deliberate removal or rename |
| `brain-assist/tests/test_sqlite_schema_reopen.py` | a SQLite store can open its file twice with the same schema | make the DDL idempotent; add your new store to the hand-kept list |

### Coverage (local, report only)

CI does not measure coverage and there is no gate. To see the number for a suite on your machine:

```bash
pip install pytest-cov
cd brain-assist && python -m pytest tests -q --cov=assist --cov-report=term-missing:skip-covered | tail -40
cd eri-brain-mcp && python -m pytest tests -q --cov=. --cov-report=term
```

Use it to find the files with no test at all, not to chase a percentage.
