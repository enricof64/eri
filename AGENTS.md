# AGENTS.md — working on ERI with an AI coding agent

This file is for AI coding agents (Claude Code, Codex, Cursor, Pi, Aider…) and
for the humans driving them. It is read at the start of every session, so it is
kept short. The task-oriented guides are in [`docs/dev/`](docs/dev/README.md).

## What this project is

ERI is a **self-hosted, multi-user platform for an everyday personal agent**:
chat, agents, voice, projects and tasks, with web, Android, iOS and desktop
clients. It started as a portable memory layer that any MCP client can plug
into, and that layer is still its core. Its modules are native, and several can be
backed by an external service (tasks run on ERI's own store or on Vikunja);
planned integrations are not features until they exist. Connectors pull a person's files, documents, photos, calendar,
notes and contacts into PostgreSQL/pgvector. Hybrid search (vectors, full text,
RRF, then a reranker) answers questions over that data. The data is exposed to
AI clients over MCP and REST, and to its own assistant, **brain-assist** ("ERI"),
which runs tools, agents and approvals for the web chat and the Android apps.
Everything runs with Docker Compose on the operator's machine, with any
OpenAI-compatible model. The architecture diagram is in
[`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).

## Repo map

| Path | Role |
|---|---|
| `packages/brain_core/` | Shared Python library: `auth/` (who is calling), `scopes/` (who sees what), `connectors/` (one file per external service), `broker.py` (verifies signed caller identity), `connector_crypto.py`, `db/` migrations, `retrieval/`, `facts/` |
| `shared/` | Modules copied into service images: `rest_auth.py`, `brain_auth.py`, `brain_oauth.py`. The connector catalog is `packages/brain_core/connectors/`. |
| `eri-brain-api/` | Main REST API (port 8050): memories, journal, users, connector registry, MCP tokens, `/v1/ask` |
| `eri-brain-ingest/` | Scheduled ingest of every connector into RAG and memories |
| `eri-rag-api/` | Document search: chunking, hybrid search, RRF, reranking (port 8771) |
| `eri-brain-mcp/`, `eri-coding-mcp/`, `eri-mcp/` | The two MCP servers (FastMCP) for personal memory and coding sessions, and the ONE image/process that runs them (`eri-mcp/Dockerfile`, `python -m eri_mcp`, listeners picked by `MCP_ENDPOINTS`) |
| `eri-core/` | The core image: `eri_core/` is the supervisor that runs the roles `ERI_ROLES` names (api, rag, dashboard, mcp, auth) from one image (`eri-core/Dockerfile`, `docker-compose.core.yml`); the services' own images and compose names stay for the per-service topology |
| `eri-brain-dashboard/` | Web UI: static ES modules served by nginx, **no build step**. It is also the reverse proxy (8769 LAN/admin, 8770 behind OIDC). |
| `brain-assist/` | The assistant server: chat/voice turns, built-in tools, custom agents, MCP/OpenAPI tool servers, approvals, history, tasks, ERI Code API. Its contract is [`docs/brain-assist/SPEC.md`](docs/brain-assist/SPEC.md). |
| `integrations/mealie/`, `integrations/portfolio-tracker/`, `integrations/open-wearables/` | One directory per external service: the OpenAPI **tool server** (`server/`, images `chef-agent`, `finance-agent`, `health-agent`), the agent preset (`agent/`) and scripts/SQL, for the specialised agents (ERI Chef, Finance, Health) |
| `code-runner/`, `code-sandbox/`, `code-docker-proxy/` | ERI Code: runner, per-prompt sandbox image, Docker API allowlist proxy |
| `attachment-gate/`, `attachment-sandbox/` | Inbound e-mail attachments (SPEC §844, profile `attachments`): the gate (quarantine, clamd, audit, launches the sandbox) and the throw-away worker image; the pure logic is `packages/brain_core/attachments/`. The agent never opens an attachment |
| `browser-agent/` | ERI's browser (SPEC §157): headless Chromium (Playwright) that the `browser_*` tools drive, and its egress proxy (`browser-egress`) |
| `apps/eri-cli/` | The `eri` CLI (`cli/`, Pi re-bodied) and the ERI layer on Pi shared with ERI Code (`core/`): npm workspace, TypeScript. ADR 0006, SPEC §93 |
| `wa-bridge/` | WhatsApp linked-device bridge, in **Go** (whatsmeow) |
| `integrations/eri-capture/` | Records coding sessions of any CLI into the Second Brain (SPEC §810) |
| `noop-bridge/`, `vdirsyncer/`, `codegraph/` | Small sidecars: wearables bridge, CardDAV sync, code-graph MCP |
| `apps/brain-android/` | Kotlin Multiplatform Gradle build: apps `androidApp` (ERI Brain + Assist), `app-chat`, `app-notes`, `app-tasks`, `app-phone`, `app-messaggi`, `app-auto`, the iOS framework modules `app-ios-*`, plus `core:*` libraries. The iOS shells (Swift) are in `apps/brain-ios/`, the desktop shells in `apps/eri-desktop/` |
| `integrations/` | Per external service ERI Brain relies on (`mealie/`, `wealthfolio/`, `open-wearables/`: tool server + agent preset + scripts), plus code run by *other* hosts: `hermes/` (optional Hermes memory-provider plugin), `broker-example/` (minimal tool server) |
| `scripts/` | Cron jobs (consolidation, digests), backfills, backup/restore, and the dashboard linters `i18n-lint.mjs` / `ui-lint.mjs` |
| `tests/` | Repo-level regression tests for `shared/` and cross-service rules |
| `docs/` | `brain-assist/SPEC.md` (contract, numbered §), `adr/`, `design/` (design docs before big changes), `deploy/`, `identity/`, `i18n.md`, `dev/` (these guides) |
| `docs-index/`, `matrix-login-proxy/` | Local docs search (SPEC §781) and the read-only login lookup over the WhatsApp Matrix bridge's database; both have their own test suite in `tests.yml` |
| `models/`, `i18n/`, `weblate/` | Local model definitions (`docker-compose.models*.yml`), the shared translation sources, the translation server setup |
| `docker-compose.yml`, `.env.example` | The whole stack. Optional services sit behind profiles: `auth`, `code`, `chef`, `finance`, `health`, `browser`, `rerank`, `convert`, `calendar`, `search`, `attachments`, `attachments-image`, `whatsapp`; the overlays `docker-compose.{core,memory,matrix,contacts,models,models-gpu,mcp-split,core-mcp}.yml` add `models`, `voice`, `documents`, `assist`, `split`. |

Each service directory has the same name as its compose service and its
published image (`.github/images.json`); a rename moves all three together.

## Before every push: `scripts/precheck.sh`

Run `scripts/precheck.sh` (agents: always, before `git push` and before opening or
updating a PR). It reads `git diff origin/main...HEAD`, runs only the checks the
touched files can break (conflict with `origin/main`, commit hygiene, ruff, i18n
and UI lint, SPEC numbers, privacy-guard, pins/licences/runner rules, the touched
tests, the Android hard-coded-string ratchet), cheapest first, offline, no model.
`--fast` keeps to the seconds-long ones, `--all` runs everything. Exit 0 means push;
exit 1 means fix first (a `skip` line is a check that could not run, not a pass).
It is a filter, not the judge: CI still runs the full set. Details:
[`docs/dev/ci-policy.md`](docs/dev/ci-policy.md#before-you-push-scriptsprechecksh).

## Run the checks exactly as CI does

The CI is `.github/workflows/checks.yml`. Python is 3.14 (production, every
Python image); Node is 22.

```bash
pip install --require-hashes -r .github/requirements-ci.lock && pip install ruff==0.14.2

# Versions that can float (base images, installs, actions, :latest)
python3 .github/scripts/pin-check.py

# Lint (Python + dashboard)
ruff check --config .github/ruff.toml .
node scripts/i18n-lint.mjs
node scripts/ui-lint.mjs                       # --update only after a deliberate cleanup
node --test eri-brain-dashboard/tests/*.test.mjs

# Python suites: each one runs from its own directory
(cd packages && python -m pytest brain_core -q)
(cd tests && PYTHONPATH=$PWD/../shared python -m pytest . -q)
(cd integrations/hermes && python -m pytest tests -q)
(cd eri-brain-ingest && python -m pytest . -q)
(cd eri-rag-api && python -m pytest . -q)
for d in eri-brain-api brain-assist code-runner code-docker-proxy \
         integrations/mealie/server integrations/portfolio-tracker/server \
         integrations/open-wearables/server noop-bridge browser-agent \
         eri-brain-mcp eri-coding-mcp eri-mcp eri-core attachment-gate; do
  (cd $d && python -m pytest tests -q) || break
done

(cd integrations/eri-capture && python -m pytest tests -q)
(cd docs-index && python -m pytest tests -q)
(cd matrix-login-proxy && python -m pytest tests -q)
(cd brain-assist && ASSIST_TEST_LANG=it python -m pytest tests/test_lang_it_sanity.py -q)

# eri-pi (Node 22): the CLI and the shared layer
(cd apps/eri-cli && npm ci && npm run lint && npm test)

# Go (wa-bridge)
(cd wa-bridge && test -z "$(gofmt -l .)" && go vet ./... && go test ./... -count=1)
```

To run Android, use JDK 17 and an Android SDK (platform 36); in a container is
fine. From `apps/brain-android/`:

```bash
./gradlew --no-daemon :core:model:testDebugUnitTest :core:network:testDebugUnitTest \
  :core:assist:testDebugUnitTest :core:onboarding:testDebugUnitTest \
  :<app>:testDebugUnitTest :<app>:lintDebug :<app>:assembleDebug
# <app> = androidApp | app-chat | app-notes | app-tasks | app-phone | app-messaggi | app-auto (tasks per app: .github/android-apps.json)
```

Details, including the containerised build: [`docs/dev/android.md`](docs/dev/android.md).

## Conventions

- **Language.** English first.
  - **Specs, docs, UI strings, prompts and tool descriptions are written in English.** A person-facing text is a key in a translation catalogue (the dashboard's `locales/*.json`, `i18n/src/`, `texts.py` dictionaries in brain-assist, Android string resources) with an `en` value; Italian (`it`) is a translation, never the only version.
  - **Docs, specs, READMEs, new comments, commit messages and PR descriptions are written in English only.** Italian stays ONLY in the interface translations (`it` catalogues) and in data (e.g. the agents' manuals). There are no `.it.md` twins: do not add them. `scripts/docs-language-check.py` (CI) fails on any `.md` in Italian outside the allow-list, and on a new Italian string in an English catalogue; its baseline only shrinks.
  - **Historical exceptions are allowed and stay as they are:** Italian comments in older code (most of brain-assist up to SPEC §15, the dashboard, workflow comments), Italian identifiers (`operation_id` such as `cerca_ricette`, tab and module names such as `Messaggi`, test names), the Italian historical SPEC sections 0000-0016 (they carry a banner) and the data manuals of the chef and health agents (content for the assistant, not documentation).
  - Match the file you are editing for comments; a new module gets English docstrings and comments. `brain_core/connectors/` keeps comments in Italian and docstrings in English.
  - Do not translate existing comments or rename existing identifiers in a PR that does something else.
  - The server's default language is English (`ASSIST_LANG`); an installation that wants Italian sets `ASSIST_LANG=it`.
- **Comment the *why*, not the *what*.** Hard-won traps (an API quirk, a header that must be overwritten) stay next to the code that avoids them.
- **Text for the model is product surface.**
  - Tool descriptions, OpenAPI `summary`/`description`, `Field(description=…)` and parameter descriptions are what the LLM reads. Make them short and imperative: say when to use the tool and what it returns.
  - Tools return compact **text** (lines or markdown tables), not raw JSON, under 4000 characters (`tools.clip`).
  - Everything the model reads is English, domain tools included; the reply language comes from the user's locale. Strings shown to a *person* go through translations: the dashboard's `locales/*.json`, or `texts.py` dictionaries in brain-assist.
- **operation_id.** Every tool-server endpoint sets an explicit `operation_id` in snake_case, as a verb or noun (`cerca_ricette`, `registra_operazione`). It becomes the tool name `oapi__<slug>__<operation_id>`, at most 64 characters, so do not rename it casually: agent presets reference it.
- **Dashboard.** No bundler, no `package.json`, no CDN; libraries are vendored in `eri-brain-dashboard/vendor/`.
  - `js/i18n.js` must not import anything.
  - `js/app.js` has no top-level `await`.
  - Every new UI string is a key in `i18n/src/en/web.json`; `locales/*.json` is generated (`node scripts/i18n-generate.mjs`), never edited by hand.
- **SPEC.** Anything that changes the contract between brain-assist and its clients (endpoints, WS messages, tools, env vars) updates the SPEC **in the same PR**. The SPEC is one file per numbered section in `docs/brain-assist/spec/` (`NNNN-slug.md`); `docs/brain-assist/SPEC.md` is only a short entry point. **Never edit `SPEC.md` or an index to add a section.**
  - New top-level section: `python3 scripts/spec-new.py "short-slug"` (next free number, reserved on the remote as `refs/spec-numbers/NNNN` so two agents never get the same one; file from a template, heading `## N. Title (YYYY-MM-DD, branch \`feat/…\`)`). Extend an existing feature with `### N.M` sub-sections inside that section's file. `python3 scripts/spec-sections.py --find N` prints the file of `§N`.
  - Numbers (§) are stable and never reused; cite them as `SPEC §N` (no need to name the file).
  - Two PRs can pick the same number: CI reports a **DUPLICATE NUMBER**. The later one runs `python3 scripts/spec-renumber.py N` (renames the file, fixes the heading and the references your branch added), checks `git diff`, pushes.
  - A branch started before the split that appended to the old monolithic `SPEC.md`: do not take the old file back. `git merge origin/main`, keep main's `SPEC.md`, then `python3 scripts/spec-rescue.py` (details in CONTRIBUTING.md).
  - The index is generated, never committed: `python3 scripts/spec-sections.py --index` writes the git-ignored `spec/INDEX.md`.
  - Big trade-offs also get an ADR in `docs/adr/NNNN-title.md`.
- **Dependencies.** Standard library plus what is already used (`fastapi`, `httpx`, `cryptography`). A new dependency needs a reason in the PR.
- **Pinned versions.** Nothing installed by an image or a workflow may float ([`docs/dev/pinning.md`](docs/dev/pinning.md)). `requirements.txt` holds the intent (ranges); images install only the hashed `requirements.lock`, so after editing a `requirements.txt` run `scripts/lock-requirements.sh <service>` and commit both. Base images are `repo:x.y.z@sha256:…`, npm packages `name@x.y.z` (or `npm ci` with a lockfile), actions `@<commit sha> # vX.Y.Z`. `pin-check.py` enforces it; exceptions go in `.github/pin-allowlist.txt` with a reason.
- **Commits.** Use the Conventional Commits style used in history: `feat(scope): …`, `fix(scope): …`, `docs: …`. Mention the SPEC § when there is one. If an AI helped, end the message with the single trailer `Assisted-by: AI` (no model name); never a session link or a `Co-Authored-By:` naming an AI (CI fails the PR). There is no sign-off requirement: contributions are MPL-2.0 inbound = outbound ([CONTRIBUTING.md](CONTRIBUTING.md#licence-of-contributions)).

## Hard rules (a PR that breaks one is not mergeable)

1. **Multi-user, always.** Every request acts **for the caller only**.
   - Identity comes from `brain_core.auth` (`Actor`) in the core services, from `principal` in brain-assist, and from the **signed broker identity** (`X-Brain-Identity`, verified with `brain_core.broker.verify`) in tool servers.
   - Never take "which person" from an API parameter, a prompt or an unsigned header in production.
   - Data access goes through scopes (`ensure_scope`, `require_scope`).
2. **Connectors are per user** unless they are genuinely shared (`SCOPE_SHARED`, admin-configured, with a routing rule that assigns an owner). A person's credentials reach a tool server only through the broker (`X-Brain-Connectors`), only for connectors the server declares and the operator trusts.
3. **Never hard-code people, hosts or domains.**
   - No user ids, names, e-mails, LAN IPs, hostnames or personal domains in code, tests, fixtures or docs. Configuration comes from env, Gradle properties or `/v1/me`.
   - Tests use fictional people (`alice`, `bob`) and reserved names (`*.example`, `*.test`, `192.0.2.x`).
4. **Secrets never in code, logs or URLs.**
   - Use env vars or `*_FILE` mounts, documented in `.env.example`. Compare tokens with `hmac.compare_digest`.
   - Connector secrets are encrypted at rest (`connector_crypto`). No `print`.
   - Logs never include tokens, broker headers or message bodies; `toollog` drops secret-looking args.
   - gitleaks runs on every PR. If you leak a secret, **rotate** it; deleting it is not enough.
5. **SSRF.** A URL that comes from a user, a connector or a document is fetched only after validation.
   - brain-assist: `mcp_client/netguard.py`.
   - Tool servers: an allowlist of configured base URLs (`*_ALLOWED_URLS`), or a public-IP check for arbitrary web URLs (see `integrations/mealie/server/chef_agent/video.py`).
   - No redirects to private addresses, and no `servers` taken from a remote OpenAPI document.
6. **Write tools need approval.**
   - Built-in writes use the two-step draft and `confirm_id` flow.
   - MCP/OpenAPI tools: every non-GET is a write and goes through a phone approval unless the owner marks it `trusted`.
   - Tool servers that change real data add their own preview/`conferma` gate. Never auto-approve; a "yes" typed in chat is not an approval.
7. **Tests use no network and no real data.** Stub HTTP with `httpx.MockTransport` or the fakes in each `tests/conftest.py`. Stub databases with doubles or SQLite in a tmpdir. If a test needs a live service, it is testing the service, not the code.
8. **Never commit personal data.** Read `.gitignore` before adding paths. Live datadirs, `.env`, keystores and exports stay out. See [Personal data](#personal-data) below: it applies to code, tests, fixtures, docs, commit messages and PR text.

## Personal data

This repository is public. **No real personal data, ever** — not as an "example", not in a test, not in a commit message or a PR description. A real birthday, a real contact's name, the ID of a real WhatsApp group, a phone number from a real address book: none of them belong here, even if they are "just test data".

- Invent the data, and make it look invented:
  - people: Alice, Bob, Carol (or Mario Rossi only with obviously fake details); organisations: Acme Care, Example Corp;
  - e-mail and domains: `alice@example.com`, `*.example`, `*.test`;
  - phones: `+1 555 0100`, the French fiction range `+33 6 39 98 xx xx` (`06 39 98 xx xx`), `+39 000 …`;
  - IPs: `192.0.2.x`, `198.51.100.x`, `203.0.113.x` (RFC 5737); not your LAN;
  - WhatsApp JIDs: `1234567890@g.us`, `5550100000@s.whatsapp.net`; coordinates with at most 2–3 decimals or a public landmark; dates of birth: `1990-01-01` with Alice.
- The real data lives on the server (Monica, the WhatsApp bridge, the databases). If a test needs realistic structure, build it from invented values; never copy a row.
- **privacy-guard** enforces this ([`docs/dev/privacy-guard.md`](docs/dev/privacy-guard.md)): global git hooks and the coding-agent hooks (Claude Code, Codex, Pi) with the owner's private blocklist, the ERI Code runner before every push, and the required `Privacy` CI check (generic rules only). A finding names only `file:line` and a category, never the value.
  - `fingerprint:*` = the value is on the owner's private blocklist. Remove it; it cannot be allowlisted.
  - A generic rule (`private-ip`, `email`, `phone`, `whatsapp-jid`, `coordinates`, `host-path`, `birthdate`) firing on an obviously invented value: change the value to one of the forms above; only if that is impossible, add `privacy-guard: allow` on the line and say why in the PR.
  - **Never** bypass the hooks (`--no-verify`, `-n`, `core.hooksPath`): the agent hooks deny it. If you are blocked, stop and tell the owner.

## CI and publishing

- **PR** (`pr.yml`): a **draft** runs only the light checks (the fast gates in `checks.yml`: gitleaks, licences, pins always; ruff and the linters only when the PR touches code they read; privacy; path-scoped extras). A PR that is **not a draft** also runs the full set on every push (`tests.yml`, `images.yml`, the touched Android apps, install smoke, iOS compile), only after the gates are green (`needs:`), and `Checks result` is red unless it passed. The label `ci:full` is a no-op. The commit status `Full CI` is `pending` for a draft and `success` at once for docs-only PRs. One feature is one PR, merged one at a time. See [`docs/dev/ci-policy.md`](docs/dev/ci-policy.md).
- **Images.** `images.yml` builds only the services whose Dockerfile inputs changed. The catalog in `.github/images.json` maps each service to the paths its `COPY` lines read (`tests/test_image_catalog.py` fails if a `COPY` is missing from it).
  - One job builds every touched image, then `.github/scripts/image-smoke.sh` starts each one offline (imports resolved inside the image, real import, or the real CMD + health check). Only an image that passes is pushed: tests run the source tree and cannot see a file the Dockerfile forgot (eri-brain-api/app_login.py, 2026-10-20). A new service needs a case in `image-smoke.sh`.
  - Same-repo PRs publish to GHCR as `pr-<N>` and `sha-<head>`.
  - The merge to `main` (`publish.yml`) retags the PR image `sha-<main>` and `dev` without rebuilding. `latest` is moved only by a plain stable `vX.Y.Z` tag that is the highest one (`.github/scripts/image-channel.sh`); a `v*` tag publishes `X.Y.Z`, `X.Y` and `X` (a pre-release suffix gets only its own tag).
  - A new service, or a new `COPY`, **must be added to `.github/images.json`**.
- **Merge gate.** The `main` ruleset requires two checks: "Checks result" (the job that summarises all the others) and "Privacy guard". The `Full CI` commit status is enforced by the maintainer when merging, not by GitHub.
- **Android.** `_android-app.yml`: unit tests, lint, then a debug APK, in one Gradle run for all the apps a PR touches (catalog: `.github/android-apps.json`). `android-apk.yml` calls it on `main` for the apps a merge touched; the per-app `android-*-apk.yml` are manual.
  - `versionCode = BRAIN_VERSION_OFFSET + git rev-list --count HEAD`, `versionName = 1.0.<code>` (debug builds). Releases are separate: `android-release.yml` (manual, per app, `channel` dev or stable, tags `<app>-vX.Y.N`) and `ios-testflight.yml` (tags `ios-<app>-vX.Y.Z`); only the apps actually changed get a release. See `docs/dev/android.md`.
  - All apps are signed with one key, taken from a CI secret.
  - A PR's APK is promoted on merge if the app files did not change.
- **Runners.** The repository is public and runs on GitHub-hosted runners: the `CI_RUNNER` variable is unset (default `ubuntu-24.04`; `tests.yml` reads `CI_RUNNER_TESTS` first, also unset). Every `runs-on` of a job reachable from a pull request carries a fork guard (fork PRs fall back to `ubuntu-24.04`; gate `runner-guard-check.py`; manual, scheduled and tag-only workflows are exempt by design): copy it into new jobs, never use `pull_request_target`. Still avoid self-hosted runners on a public repo.

## Definition of done

- [ ] Every CI command above that touches your change passes locally. New behaviour has an offline test.
- [ ] Multi-user: you asked "what if a *second* person calls this?" and wrote a test where the second person is refused or sees only their own data.
- [ ] No hard-coded person, host, domain, IP or secret. New config is an env var in `.env.example` (and in `docker-compose.yml` if a service needs it). `.env.full` and `docs/operate/env-reference.md` are generated and git-ignored: **never commit them** (`python3 scripts/env-audit.py --write` only to read them). **Document every new variable in the same PR**: a row in the page for its area under `docs/operate/env/` (or a commented line in `.env.example`); `python3 scripts/env-audit.py --check` fails CI on an undocumented variable.
- [ ] Write paths go through approval; fetched URLs go through the SSRF guard.
- [ ] Model-facing text (tool descriptions, summaries) is clear. UI strings are in `en.json` and `it.json`.
- [ ] A SPEC section file (`scripts/spec-new.py`) is added or updated, if the contract changed; `SPEC.md` itself is not touched. `.github/images.json`, the `image-smoke.sh` case and `tests.yml` are updated, if you added a service or a test suite.
- [ ] The PR description says what changed, why, and what the old behaviour was. "Compiles", "tested" and "run for real" are kept distinct.

## Guides

[`docs/dev/`](docs/dev/README.md) has these guides:
- architecture and request lifecycle
- connectors
- tool servers
- built-in tools and agent presets
- Android
- dashboard
- testing and CI
- security and privacy
- deploying your own instance
