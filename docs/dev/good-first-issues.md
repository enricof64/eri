# Good first issues

Twenty small, well-bounded jobs for someone who has just arrived. Each one
was found by reading the code or the SPEC, and every file named here exists on
`main` today. They are **not yet GitHub issues**: this list is the draft that
the maintainers turn into issues (none is open yet; title,
labels and body below are ready to paste). If you read this on GitHub and the
issue already exists, go to the issue: it has the discussion.

How to use this page:

1. Read [getting-started](getting-started.md) and set up only what your job needs.
2. Pick one. Comment on the issue ("I'm taking this") so two people do not do
   the same job. Anything marked *ask first* needs an answer before you code.
3. Keep the pull request to that one job. Run `scripts/precheck.sh`, use invented data
   only.
4. Stuck? Ask in the issue, with the command you ran and its output.

Difficulty: **easy** (a few hours, one file, no domain knowledge), **medium**
(a day, you must read a SPEC section or a neighbouring module), **hard**
(several days, agree the scope first). "Ask" names the area whose reviewer
(see `.github/CODEOWNERS`) answers in the issue. Discussions are off: questions
go in the issue or the pull request.

| # | Title | Area | Difficulty |
|---|---|---|---|
| 1 | Add offline tests for the map tile proxy (`maptiles.py`) | brain-assist | easy |
| 2 | Add offline tests for `doc_files.py` (document file URLs) | brain-assist | easy |
| 3 | Add tests for `notes_internal.py` (internal notes proxy) | brain-assist | medium |
| 4 | Add tests for the shared-services routes of eri-brain-api | eri-brain-api | medium |
| 5 | Add tests for the two tiny brain-assist routers `undo_log_routes.py` and `needs_you_routes.py` | brain-assist | easy |
| 6 | Add a test for `scripts/reconcile-connections.py` | scripts | medium |
| 7 | Write a README for `eri-rag-api` | docs | easy |
| 8 | Write a README for `eri-brain-ingest` | docs | easy |
| 9 | Write a README for `code-runner` (ERI Code runner) | docs | medium |
| 10 | Write `docs/dev/eri-pi.md`: a contributor guide for the `eri` CLI and QuERI | docs | medium |
| 11 | Add a glossary: `docs/dev/glossary.md` | docs | easy |
| 12 | Add a relative-link checker for Markdown docs | tooling | medium |
| 13 | The README and quickstart say notes are "Nextcloud only today": correct them | docs | easy |
| 14 | Fix the Settings > Features row for notes (it shows "missing" for people on the internal store) | brain-assist | medium |
| 15 | CalDAV: do not mangle a server whose DAV root is not `/dav/` | brain-assist | medium |
| 16 | Lower the i18n key-order warnings (17 today) to zero | i18n | easy |
| 17 | Add a French draft of the error texts (`errors.json`, 51 keys) | i18n | easy |
| 18 | Clean the `unescaped-markup` ratchet in `eri-brain-dashboard/js/tabs/crm.js` | web | easy |
| 19 | Settings smoke: add a fixture for the flag-gated "spaces" section | web | medium |
| 20 | Port the SiYuan source into the `Connector` interface (`list` / `fetch`) | connectors | hard |

## 1. Add offline tests for the map tile proxy (`maptiles.py`)

> **Done.** `brain-assist/tests/test_map_artifact.py` already covers the range check, the missing `MAP_TILES_URL`, the upstream pass-through and the 204 case through the route. Only the upstream error branches (502) are not pinned; take those if you want this one.

- **Suggested labels:** `good first issue`, `brain-assist`, `easy`
- **Ask:** brain-assist reviewers

**Issue body (paste as is)**

> `assist/maptiles.py` is a 70-line proxy for vector map tiles. A search for its module name in `brain-assist/tests/` finds nothing, so its validation (the part that stops a client from asking an upstream for arbitrary tiles) is not pinned. Read two existing tests that use the app fixtures in `tests/conftest.py` first, and follow their style: offline, fictional users (`alice`, `bob`), no real URLs (`*.example`).
>
> **Files**
>
> - `brain-assist/assist/maptiles.py`
> - `brain-assist/tests/conftest.py` (fakes to reuse)
>
> **Done when:** A new `brain-assist/tests/test_maptiles.py` covers: zoom above 15 and a tile index outside `0..2^z-1` give 404 `tiles.out_of_range`; no `MAP_TILES_URL` gives 404 `tiles.no_tiles`; a configured upstream is called with `{z}/{x}/{y}` substituted (stub it with `httpx.MockTransport`, no network). `cd brain-assist && python -m pytest tests/test_maptiles.py -q` passes.
>
> Before you start: read [AGENTS.md](../../AGENTS.md) (hard rules), run `scripts/precheck.sh` before pushing, and use invented data only.

## 2. Add offline tests for `doc_files.py` (document file URLs)

> **Done.** `brain-assist/tests/test_pdf_pages.py` already covers `file_url` through the document route. Direct tests of `servable` and `has_pages` and of the fetch errors are still open.

- **Suggested labels:** `good first issue`, `brain-assist`, `easy`
- **Ask:** brain-assist reviewers

**Issue body (paste as is)**

> `doc_files.py` decides whether a RAG document can be opened as a file and builds its `/v1/app/document/file` URL. The module name does not appear in any test. Check first (`grep -rn doc_files brain-assist/tests`) that no test covers it through a route; if one does, pick `notes_internal.py` instead (next issue).
>
> **Files**
>
> - `brain-assist/assist/doc_files.py`
> - `brain-assist/tests/`
>
> **Done when:** `brain-assist/tests/test_doc_files.py` covers `has_pages`, `servable`, `file_url` and `with_file_url` (what is served, what is refused, the user id in the URL); the helper that fetches a file is stubbed. Suite passes offline.
>
> Before you start: read [AGENTS.md](../../AGENTS.md) (hard rules), run `scripts/precheck.sh` before pushing, and use invented data only.

## 3. Add tests for `notes_internal.py` (internal notes proxy)

- **Suggested labels:** `good first issue`, `brain-assist`, `medium`
- **Ask:** brain-assist reviewers; read SPEC §246 first

**Issue body (paste as is)**

> `assist/notes_internal.py` talks to the internal notes store (SPEC §246). The contract suite exercises the *backend selector*; this thin proxy layer (ETags, error mapping) is not named by any test. The multi-user rule in AGENTS.md applies: write the test in which a second person is refused or sees only their own data.
>
> **Files**
>
> - `brain-assist/assist/notes_internal.py`
> - `brain-assist/tests/test_notes_contract.py` (shows how a notes backend is faked)
> - `eri-brain-api/notes_store.py`
>
> **Done when:** A test file that drives `list_notes`, `categories` and the ETag helpers (`_quoted`, `_with_etag`) against a faked eri-brain-api (`MockTransport`), including a second person who never sees the first person's notes. The error mapping of `_fail` is asserted. Passes offline.
>
> Before you start: read [AGENTS.md](../../AGENTS.md) (hard rules), run `scripts/precheck.sh` before pushing, and use invented data only.

## 4. Add tests for the shared-services routes of eri-brain-api

- **Suggested labels:** `good first issue`, `eri-brain-api`, `medium`
- **Ask:** eri-brain-api reviewers

**Issue body (paste as is)**

> `shared_services.py` (75 lines) exposes admin-configured, shared connector settings. Nothing in `eri-brain-api/tests` or `tests/` mentions it. The point is the permission matrix, in the style of the existing isolation matrix.
>
> **Files**
>
> - `eri-brain-api/brain_api/shared_services.py`
> - `eri-brain-api/tests/conftest.py`
>
> **Done when:** `eri-brain-api/tests/test_shared_services.py` checks: any actor can list connectors, only an admin can `GET` or `PATCH` a shared service, and a non-admin gets 403; a bad payload gets 422. Uses the doubles from `tests/conftest.py` (no database).
>
> Before you start: read [AGENTS.md](../../AGENTS.md) (hard rules), run `scripts/precheck.sh` before pushing, and use invented data only.

## 5. Add tests for the two tiny brain-assist routers `undo_log_routes.py` and `needs_you_routes.py`

- **Suggested labels:** `good first issue`, `brain-assist`, `easy`
- **Ask:** brain-assist reviewers

**Issue body (paste as is)**

> Both files are under 30 lines and are not referenced by name from any test. Check with `grep -rn 'undo_log_routes\|needs_you_routes' brain-assist/tests` first: the underlying modules (`undo_log.py`, `needs_you.py`) may already be tested, in which case test only the HTTP layer.
>
> **Files**
>
> - `brain-assist/assist/undo_log_routes.py`
> - `brain-assist/assist/needs_you_routes.py`
> - `brain-assist/assist/undo_log.py`
> - `brain-assist/assist/needs_you.py`
>
> **Done when:** One test file per router with: an unauthenticated call is refused; a call by `alice` never returns `bob`'s entries; the happy path returns the documented shape. Passes offline.
>
> Before you start: read [AGENTS.md](../../AGENTS.md) (hard rules), run `scripts/precheck.sh` before pushing, and use invented data only.

## 6. Add a test for `scripts/reconcile-connections.py`

- **Suggested labels:** `good first issue`, `scripts`, `medium`
- **Ask:** whoever reviews `scripts/` changes

**Issue body (paste as is)**

> Six scripts in `scripts/` are not named in any test (`memory-doc-classify-dryrun.py`, `memory-factkey-restore.py`, `monica-avatar-proposal.py`, `photo-geo-backfill.py`, `public-launch-redact-texts.py`, `reconcile-connections.py`). This one is 189 lines and changes data, so it is the one that most deserves a test. Do not run any of them against a real instance.
>
> **Files**
>
> - `scripts/reconcile-connections.py`
> - `tests/` (see tests/test_relabel_ownership.py for a script test)
>
> **Done when:** `tests/test_reconcile_connections.py` imports the script's pure functions (or runs `main` against a fake HTTP/DB), proving a dry run changes nothing and a real run changes only what the report lists. Offline, fictional users. `cd tests && PYTHONPATH=$PWD/../shared python -m pytest test_reconcile_connections.py -q` passes. If the script needs refactoring to be testable, keep the refactor in a separate commit.
>
> Before you start: read [AGENTS.md](../../AGENTS.md) (hard rules), run `scripts/precheck.sh` before pushing, and use invented data only.

## 7. Write a README for `eri-rag-api`

> **Done.** `eri-rag-api/README.md` exists. Pick the next folder without one.

- **Suggested labels:** `good first issue`, `docs`, `easy`
- **Ask:** docs reviewers

**Issue body (paste as is)**

> Most service folders have no README: `eri-rag-api`, `eri-brain-api`, `eri-brain-ingest`, `eri-brain-mcp`, `eri-coding-mcp`, `code-runner`, `chef-agent`, `finance-agent`, `eri-pi`. Open one issue/PR per folder; keep each README under about 100 lines and link to the deeper guide instead of copying it.
>
> **Files**
>
> - `eri-rag-api/` (no README today)
> - `eri-rag-api/server.py`
> - `docs/dev/architecture.md`
>
> **Done when:** `eri-rag-api/README.md` (English) says what the service does, its port, the main endpoints (read them from the code), the env vars it reads (grep `os.getenv`, check `.env.example`), how to run its tests (`cd eri-rag-api && python -m pytest . -q`) and links to `docs/ARCHITECTURE.md`. Every claim is checked in the code.
>
> Before you start: read [AGENTS.md](../../AGENTS.md) (hard rules), run `scripts/precheck.sh` before pushing, and use invented data only.

## 8. Write a README for `eri-brain-ingest`

> **Done.** `eri-brain-ingest/README.md` exists. Pick the next folder without one.

- **Suggested labels:** `good first issue`, `docs`, `easy`
- **Ask:** ingest reviewers

**Issue body (paste as is)**

> Same family as the previous issue; this one has the most moving parts, so it is medium-small. Read `docs/dev/connectors.md` first and link to it.
>
> **Files**
>
> - `eri-brain-ingest/` (no README today)
> - `eri-brain-ingest/ingest.py`
> - `eri-brain-ingest/ingest_core/sources/`
> - `docs/dev/connectors.md`
>
> **Done when:** `eri-brain-ingest/README.md` explains: what it ingests and on what schedule, where a source lives (`ingest_core/sources/`), how it gets each person's credentials, how to run `python -m pytest . -q` here, and the fixtures folder (`fixtures/` is excluded from the privacy scan on purpose: say so). No claim without a file reference.
>
> Before you start: read [AGENTS.md](../../AGENTS.md) (hard rules), run `scripts/precheck.sh` before pushing, and use invented data only.

## 9. Write a README for `code-runner` (ERI Code runner)

- **Suggested labels:** `good first issue`, `docs`, `medium`
- **Ask:** ERI Code maintainers; security-sensitive, ask before stating a boundary

**Issue body (paste as is)**

> ERI Code is experimental and security-sensitive; a README that states its trust boundaries correctly is valuable and cannot be done by guessing. If a boundary is unclear from the code, ask in the issue instead of writing it.
>
> **Files**
>
> - `code-runner/` (no README today)
> - `code-runner/code_runner/api.py` (endpoint list in its docstring)
> - `docker-compose.code.yml`
> - `docs/adr/0004-eri-code-read-only-auto-approval.md`
> - `docs/adr/0005-eri-code-full-access-gated.md`
>
> **Done when:** `code-runner/README.md` covers: what the runner owns (workspaces, sandbox lifecycle, policy), what it does *not* hold (no docker socket, no host mount: `code-docker-proxy` and `code-hostd`), the session modes, how to run its tests (they use real `git` on temp repos), and that ERI Code is experimental. Cross-check against `code_runner/api.py` and the compose overlay header.
>
> Before you start: read [AGENTS.md](../../AGENTS.md) (hard rules), run `scripts/precheck.sh` before pushing, and use invented data only.

## 10. Write `docs/dev/eri-pi.md`: a contributor guide for the `eri` CLI and QuERI

- **Suggested labels:** `good first issue`, `docs`, `medium`
- **Ask:** eri-pi maintainers

**Issue body (paste as is)**

> The `docs/dev/` folder has guides for Android, the dashboard, tool servers and connectors, but none for `eri-pi`. Do not duplicate `apps/eri-cli/cli/README.md`, which is the *user* guide; this is the *contributor* one.
>
> **Files**
>
> - `apps/eri-cli/cli/README.md`
> - `apps/eri-cli/core/src/index.ts`
> - `apps/eri-cli/package.json`
> - `docs/adr/0006-eri-pi-shared-layer-and-cli.md`
> - `docs/dev/README.md` (add a row)
>
> **Done when:** A guide that explains the `core/` vs `cli/` split, how Pi is used (a pinned dependency, not a fork), how to run `npm ci && npm run lint && npm test`, where tests live (`core/test`, `cli/test`), how to try the CLI against a local OpenAI-compatible endpoint (`eri login --local`) and the offline behaviour. A row is added to `docs/dev/README.md`.
>
> Before you start: read [AGENTS.md](../../AGENTS.md) (hard rules), run `scripts/precheck.sh` before pushing, and use invented data only.

## 11. Add a glossary: `docs/dev/glossary.md`

- **Suggested labels:** `good first issue`, `docs`, `easy`
- **Ask:** docs reviewers

**Issue body (paste as is)**

> Terms are spread over AGENTS.md, ADRs and the SPEC. A single alphabetical page cuts the first hour of confusion. Write it in English; do not invent definitions: copy the meaning from the file you cite and link it.
>
> **Files**
>
> - `docs/dev/glossary.md` (new)
> - `docs/dev/README.md` (add a row)
> - `AGENTS.md and docs/ARCHITECTURE.md` (read-only sources)
>
> **Done when:** A glossary of the terms a newcomer meets and cannot guess: SPEC and `§N`, ADR, brain-assist, ERI Code, QuERI, Principal, Actor, scope, broker and `X-Brain-Identity`, `sbmcp_` token, tool server, connector, `confirm_id`, approval, ratchet, privacy-guard, hot path words from the code (`CANONICAL`). Each entry is two sentences and one file reference, verified in the code.
>
> Before you start: read [AGENTS.md](../../AGENTS.md) (hard rules), run `scripts/precheck.sh` before pushing, and use invented data only.

## 12. Add a relative-link checker for Markdown docs

- **Suggested labels:** `good first issue`, `tooling`, `medium`
- **Ask:** whoever reviews `scripts/precheck.py`

**Issue body (paste as is)**

> `scripts/spec-sections.py` already checks relative links inside the SPEC folder only. The rest of the documentation (700+ Markdown files) has no link check, and a rename breaks links silently. Look at how `precheck.py` registers a check before you start.
>
> **Files**
>
> - `scripts/` (new script, e.g. check-doc-links.py)
> - `scripts/precheck.py` (register it)
> - `tests/test_precheck.py`
>
> **Done when:** A stdlib-only script that walks `*.md` in `docs/`, the root and the service READMEs, checks that every relative link target exists (and, optionally, that a `#fragment` matches a heading), prints `file:line` per problem and exits 1. A test uses a temp tree with a good and a broken link. Registered in `scripts/precheck.py` as a cheap check for changed `.md` files. Run it on `main` and fix or list what it finds (do not hide them).
>
> Before you start: read [AGENTS.md](../../AGENTS.md) (hard rules), run `scripts/precheck.sh` before pushing, and use invented data only.

## 13. The README and quickstart say notes are "Nextcloud only today": correct them

- **Suggested labels:** `good first issue`, `docs`, `easy`
- **Ask:** docs reviewers; the maintainer who owns the README

**Issue body (paste as is)**

> SPEC §784 lists this as a known documentation error: `notes_backend.py` chooses the internal store when no Nextcloud connector is linked. README and quickstart are edited often, so rebase and keep the change to a few lines. Because a maintainer may be editing them, comment on the issue before starting.
>
> **Files**
>
> - `docs/install/quickstart.md` (lines mentioning "Nextcloud only")
> - `README.md` (provider table)
> - `docs/brain-assist/spec/0784-standard-providers-without-nextcloud.md`
> - `brain-assist/assist/notes_backend.py`
>
> **Done when:** Wherever the docs say notes need Nextcloud, they say instead that a person without a Nextcloud connector uses ERI's own notes store (SPEC §246), and Nextcloud Notes remains available. Files: say they work with Nextcloud or a plain folder today and that a generic WebDAV provider is coming (SPEC §784). Check open PRs touching those files first and keep your diff to the affected lines.
>
> Before you start: read [AGENTS.md](../../AGENTS.md) (hard rules), run `scripts/precheck.sh` before pushing, and use invented data only.

## 14. Fix the Settings > Features row for notes (it shows "missing" for people on the internal store)

- **Suggested labels:** `good first issue`, `brain-assist`, `medium`
- **Ask:** brain-assist reviewers; SPEC §246 and §784

**Issue body (paste as is)**

> SPEC §784.1 notes that `features.py` ties the notes row to the Nextcloud connector (`_row("notes", nc, ..., needs="nextcloud")`), which is wrong now that notes have their own store. Read `notes_backend.py` (the choice is written once per person, never derived per request) before touching it. A bug fix, not a feature: keep the change small.
>
> **Files**
>
> - `brain-assist/assist/features.py` (the `notes` row, near line 100)
> - `brain-assist/assist/notes_backend.py`
> - `brain-assist/tests/` (a features test)
>
> **Done when:** A person whose notes live in the internal store sees the `notes` feature as available; a person recorded on Nextcloud whose connector is gone still sees it as needing a link. A test covers both, plus a person with neither. Reasoning documented in the commit message.
>
> Before you start: read [AGENTS.md](../../AGENTS.md) (hard rules), run `scripts/precheck.sh` before pushing, and use invented data only.

## 15. CalDAV: do not mangle a server whose DAV root is not `/dav/`

- **Suggested labels:** `good first issue`, `brain-assist`, `medium`
- **Ask:** tasks/CalDAV maintainers; discuss the rule in the issue before coding

**Issue body (paste as is)**

> SPEC §784.1 documents the leak: a URL is treated as an explicit DAV home only when its path contains `/dav/`, otherwise the Nextcloud layout is appended. Read §784.2 for the intended design before you choose a rule, and propose it in the issue first: the same rule is duplicated in the connector.
>
> **Files**
>
> - `brain-assist/assist/tasks/caldav.py` (CalDavBackend.__init__)
> - `packages/brain_core/connectors/caldav.py`
> - `brain-assist/tests/` (existing caldav tests)
>
> **Done when:** A calendar URL with another explicit DAV layout (for example a path containing `/dav.php/`) is used as is instead of getting `/remote.php/dav/calendars/<user>/` appended; today's behaviour for Nextcloud URLs and for `/dav/` URLs is unchanged and pinned by tests; fixture URLs use `*.example` hosts.
>
> Before you start: read [AGENTS.md](../../AGENTS.md) (hard rules), run `scripts/precheck.sh` before pushing, and use invented data only.

## 16. Lower the i18n key-order warnings (17 today) to zero

- **Suggested labels:** `good first issue`, `i18n`, `easy`
- **Ask:** i18n reviewers

**Issue body (paste as is)**

> `node scripts/i18n-check.mjs` currently prints `soft {"missing":0,"extra":0,"order":17}`: 17 keys of the Italian source are not in the English order. Find them by temporarily logging the offending key where the script increments `problems.soft.order`, reorder them, re-run, then lower the baseline as `docs/i18n.md` describes. Do not edit the script's behaviour in the same PR.
>
> **Files**
>
> - `scripts/i18n-check.mjs`
> - `i18n/src/it/web.json`
> - `i18n/src/en/web.json`
> - `i18n/baseline.json`
>
> **Done when:** `node scripts/i18n-check.mjs` reports `"order":0`; the baseline is lowered in the same PR (a ratchet only goes down). Only key order changes in the Italian file, no text.
>
> Before you start: read [AGENTS.md](../../AGENTS.md) (hard rules), run `scripts/precheck.sh` before pushing, and use invented data only.

## 17. Add a French draft of the error texts (`errors.json`, 51 keys)

- **Suggested labels:** `good first issue`, `i18n`, `easy`
- **Ask:** i18n reviewers (needs a maintainer to register the language)

**Issue body (paste as is)**

> Languages are shown only at 90% translated and reviewed, and 100% of the safety strings (errors, onboarding, approvals). The 51 error texts are the smallest safety domain, so they are the best first contribution for a new language. Open the issue "language: fr" first; do not translate keys, tool IDs or product names.
>
> **Files**
>
> - `i18n/src/en/errors.json` (the source)
> - `i18n/config.json` (language registration, done by a maintainer)
> - `docs/translating.md`
>
> **Done when:** `i18n/src/fr/errors.json` has all 51 keys, placeholders (`{name}`) unchanged, translated by a French speaker (a machine draft must say so in the PR and be reviewed by a human). `node scripts/i18n-check.mjs` stays green. The language is registered as `draft` by a maintainer, so it stays hidden until it reaches the thresholds in CONTRIBUTING.md.
>
> Before you start: read [AGENTS.md](../../AGENTS.md) (hard rules), run `scripts/precheck.sh` before pushing, and use invented data only.

## 18. Clean the `unescaped-markup` ratchet in `eri-brain-dashboard/js/tabs/crm.js`

- **Suggested labels:** `good first issue`, `web`, `easy`
- **Ask:** dashboard reviewers

**Issue body (paste as is)**

> These interpolations render contact data into HTML: the XSS-shaped class of bug the ratchet exists for. Read `docs/dev/dashboard.md` and the rule block at the top of `scripts/ui-lint.mjs` first. Other files with a small count (`js/tabs/crm.js` 2, `js/settings/aspetto.js` 1) are similar candidates. One file per PR.
>
> **Files**
>
> - `eri-brain-dashboard/js/tabs/crm.js`
> - `scripts/ui-lint.mjs`
> - `scripts/ui-lint-baseline.json`
>
> **Done when:** `node scripts/ui-lint.mjs` reports fewer `unescaped-markup` hits for `js/tabs/crm.js` (baseline 2 today) because the interpolations are wrapped in `escHtml()` or `t()` where they carry user text, or the hit is shown to be a false positive and left alone with a comment; the baseline is lowered in the same PR (`--update`, then review the diff). `TZ=UTC node --test eri-brain-dashboard/tests/*.test.mjs` passes.
>
> Before you start: read [AGENTS.md](../../AGENTS.md) (hard rules), run `scripts/precheck.sh` before pushing, and use invented data only.

## 19. Settings smoke: add a fixture for the flag-gated "spaces" section

> **Done.** The fixture serves `/v1/spaces` with spaces enabled and the smoke test now opens the `spazi` section in fixture mode (live mode still skips it: a real install may have spaces off). Pick another job.

- **Suggested labels:** `good first issue`, `web`, `medium`
- **Ask:** dashboard reviewers

**Issue body (paste as is)**

> The smoke test skips sections behind the `spaces` flag (`FLAG_GATED = {"spazi"}`, marked TODO). A section nobody visits in CI is where a regression hides. Read `docs/dev/settings-smoke.md` for how fixtures are served.
>
> **Files**
>
> - `eri-brain-dashboard/tests/smoke/settings_smoke.py` (the `FLAG_GATED` TODO)
> - `docs/dev/settings-smoke.md`
> - `eri-brain-dashboard/js/tabs/sistema.js`
>
> **Done when:** The smoke run in fixture mode visits the `spazi` settings section too, with a stubbed `/v1/spaces` response and the flag on; the `FLAG_GATED` skip and its TODO are removed; `python3 eri-brain-dashboard/tests/smoke/settings_smoke.py --mode fixture --dashboard eri-brain-dashboard --persona admin` passes (needs Playwright, installed from `.github/requirements-smoke.lock`).
>
> Before you start: read [AGENTS.md](../../AGENTS.md) (hard rules), run `scripts/precheck.sh` before pushing, and use invented data only.

## 20. Port the SiYuan source into the `Connector` interface (`list` / `fetch`)

- **Suggested labels:** `good first issue`, `connectors`, `hard`
- **Ask:** connectors maintainers; ask before starting

**Issue body (paste as is)**

> About a dozen connector classes (`affine`, `paperless`, `hinotes`, `immich`, `nextcloud`, `monica`, `caldav`...) have stubs whose logic still lives in `eri-brain-ingest`. SiYuan is a good model: read-only, one HTTP API. Multi-user and secrets rules apply (credentials per person, never logged). Agree the scope in the issue before starting.
>
> **Files**
>
> - `packages/brain_core/connectors/siyuan.py` (the `TODO(migration)` stubs raise `NotImplementedError`)
> - `eri-brain-ingest/ingest_core/sources/notes.py` (`ingest_siyuan`, line ~55)
> - `packages/brain_core/connectors/CONTRIBUTING.md`
> - `docs/dev/connectors.md`
>
> **Done when:** `SiYuan.list()` returns a `DocRef` per enabled notebook document with `updated` as the version, `fetch()` returns the Markdown export, `owner()` reads the notebook-to-user map from the saved routing configuration. Offline tests stub the SiYuan API with `MockTransport`. The existing ingest path keeps working until a maintainer decides to switch it over (do not delete `ingest_siyuan` in this PR).
>
> Before you start: read [AGENTS.md](../../AGENTS.md) (hard rules), run `scripts/precheck.sh` before pushing, and use invented data only.

## Not on this list on purpose

- Anything in `.github/workflows`, `.github/scripts` or `.github/actions`: it
  changes what verifies every other pull request and travels alone through
  review.
- Security-sensitive paths (identity, scopes, the credential broker, write
  approvals, SSRF guards): start with an issue and the maintainers; see
  [security.md](security.md). Read-only reports are welcome through the private
  route in [SECURITY.md](../../SECURITY.md).
- New SPEC sections: only when your change alters a contract. Use
  `python3 scripts/spec-new.py "short-slug"`, never edit `SPEC.md`.
