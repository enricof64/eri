# Contributing

Thanks for looking. This project is a working personal system being extracted
into something installable by anyone, so the most valuable contributions right
now are the ones that make it work on a machine that is not the author's.

Working with an AI coding agent (Claude Code, Codex, Cursor…)? Point it at
[`AGENTS.md`](AGENTS.md): repo map, the exact CI commands and the hard rules.
Task-oriented guides — connectors, tool servers, built-in tools, Android, the
dashboard, testing, security — are in [`docs/dev/`](docs/dev/README.md).

> **Where to start**
> - The map of the project: [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md)
> - A development environment that works, per part: [`docs/dev/getting-started.md`](docs/dev/getting-started.md)
> - Twenty small jobs to pick from: [`docs/dev/good-first-issues.md`](docs/dev/good-first-issues.md)
> - Questions: open an issue or comment on your pull request (Discussions are off)

## Good first contributions

- **An install on a machine that is not the author's, and a report of what
  broke.** `docker-compose.yml` now exists and is written for a clean clone —
  named volumes, no absolute paths, everything driven by `.env.example` — and
  the dashboard image carries its whole static tree. The evidence is thin:
  `install.sh` runs in CI on a clean Linux VM (`install-smoke.yml`), and one
  guided install on a clean Apple-Silicon Mac (2026-10-21, about 7 minutes,
  images built locally, every check green) is recorded in
  [`docs/install/quickstart.md`](docs/install/quickstart.md). No other
  hardware has reported yet. A first-run report, however unflattering, is
  worth more than any patch.
- **A new connector.** One file in `packages/brain_core/connectors/`, no
  registration step anywhere. Read
  [`packages/brain_core/connectors/CONTRIBUTING.md`](packages/brain_core/connectors/CONTRIBUTING.md)
  first — it has a fully commented template and the traps that are worth knowing
  before you start.
- **Translation and i18n.** Docs, specs and commit messages are English only;
  the interface is translated. New languages are welcome: see [Translations](#translations).
- **Tests.** See below.

## Translations

You do not need Git to translate ERI: edit the files directly (a Weblate setup
exists in `weblate/` but is not public yet). How it works, in short:

- **Where the strings live.** `i18n/src/<lang>/<domain>.json` (see
  [`i18n/README.md`](i18n/README.md)). The web dashboard reads
  `eri-brain-dashboard/locales/*.json`, which are **generated** from it: edit
  `i18n/src`, then run `node scripts/i18n-generate.mjs` and commit the result
  (CI fails otherwise). Never edit the locales by hand.
- **Add a language.** Open an issue "language: xx" (or ask in Weblate); a
  maintainer registers it as `draft` in `i18n/config.json`. Then translate;
  step-by-step: [`docs/translating.md`](docs/translating.md).
- **Rules.** Keep placeholders (`{name}`, `#`) exactly; read the context note;
  do not translate keys. **Never translate:** system prompts and tool
  descriptions, tool IDs, error codes, product names (ERI, Brain, Chat, Note,
  Task), API field names or user content.
- **Publication threshold.** A language is shown to users at **90% translated
  and reviewed**, and **100%** of the safety strings (errors, onboarding,
  approvals). Below that it stays hidden and falls back to English.
- **Review.** A second native speaker reviews every translation.
- **Machine translation** is allowed only as a **draft** and must be reviewed by a
  human before it is published.
- **Licence of translations.** By submitting a translation, through Weblate or a
  pull request, you contribute it under the same terms as any other contribution:
  **MPL-2.0** (see below), and you confirm it is your own work.
- **Check before a pull request:** `node scripts/i18n-generate.mjs --check`,
  `node scripts/i18n-check.mjs` and `node scripts/i18n-lint.mjs`.

## Repository map

One repository, one folder per part. The long version, with the files that matter and the reason for each choice, is
[`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md); this is the one-screen index of the top level.

| Folder | What it is |
|---|---|
| `brain-assist/` | The assistant: chat, agents, tools, voice, skills, mail and channels (the OpenAI-compatible API) |
| `eri-brain-api/` | The REST API of the Second Brain: people, tokens, scopes, memories, journal, notes, projects |
| `eri-brain-ingest/` | Scheduled import of every connected service into search and memory |
| `eri-brain-mcp/`, `eri-coding-mcp/`, `eri-mcp/` | The two MCP servers (personal memory; coding sessions with the code graph) and `eri-mcp`, the one image that runs them |
| `eri-rag-api/` | Document search: chunking, vector + full-text search, reranking |
| `eri-brain-dashboard/` | The web dashboard (served as static files, no build step) |
| `packages/` | Shared Python library `brain_core`: auth, scopes, connectors (one file per service), migrations, retrieval |
| `shared/` | Small modules copied into several images, and fixtures read by Python, JavaScript and Kotlin |
| `apps/` | Clients: Kotlin Multiplatform Android and shared core, iOS shells (Swift), desktop shells (Tauri) |
| `apps/eri-cli/` | TypeScript workspace: the ERI layer on the Pi agent engine, and the `eri` command line (QuERI) |
| `code-runner/`, `code-sandbox/`, `code-docker-proxy/` | ERI Code: the session runner and its policy, the per-prompt sandbox image, the Docker allow-list proxy |
| `browser-agent/` | ERI's headless browser and its egress proxy |
| `attachment-gate/`, `attachment-sandbox/` | Scanning and opening mail and chat attachments in a sandbox |
| `wa-bridge/`, `matrix-login-proxy/`, `noop-bridge/` | Messaging and data bridges: WhatsApp, Matrix login, wearable data |
| `vdirsyncer/`, `codegraph/` | Small sidecars: contacts sync, code-graph image |
| `integrations/` | Code that runs on other hosts or behind specialised agents: capture of coding sessions, a Hermes memory plugin, tool servers |
| `models/` | The model catalogue and the helper the installer uses to pick models for your hardware |
| `docs-index/` | Builds the offline documentation index that ERI Code searches |
| `install/`, `install.sh` | The installer, upgrade and hardening scripts, and the post-install smoke checks |
| `scripts/` | Repository tooling: pre-checks, linters, privacy guard, backups, the changelog generator |
| `tests/` | Repository-level tests for shared code, scripts and cross-service rules |
| `i18n/`, `weblate/` | Translation sources and the (inactive) Weblate setup |
| `docs/` | The documentation, the SPEC (`docs/brain-assist/spec/`), design notes and decision records |
| `design/` | Icon sources |
| `secrets/` | Local-only key material created by the installer (the contents are never committed) |
| `LICENSES/` | The text of every licence that applies (SPDX) |

## Ground rules

- **No new dependencies without a strong reason.** The standard library plus
  what is already vendored. One extra SDK for one connector is one more thing
  that can break the whole ingest.
- **Comment the *why*, not the *what*.** Hard-won traps — a parameter an API
  silently omits unless you ask for it, a header that must be overwritten rather
  than removed — belong next to the code that avoids them, or someone will
  "simplify" them away.
- **No secrets in logs**, ever, and no `print`.
- **Libraries must not import services.** If `brain_core` needs something from
  `server.py` or `ingest.py`, move it into `brain_core` rather than importing
  across the boundary.
- **Do not commit generated references.** `.env.full` and
  `docs/operate/env-reference.md` are git-ignored output of
  `python3 scripts/env-audit.py --write`. A new variable goes in `.env.example`,
  `docker-compose.yml` or the code that reads it; CI checks the sources and
  publishes the generated files as an artifact.
- **A new environment variable is documented in the same PR.** `python3
  scripts/env-audit.py --check` (part of `scripts/precheck.sh` and CI) fails when
  a variable that the code or a compose file reads is named in no Markdown page
  and not in `.env.example`. Add a row (`Variable | Default | What it does`) to
  the page for its area in [`docs/operate/env/`](docs/operate/env/README.md), or
  a commented example in `.env.example` for a setting people are expected to
  change. Verify the default against the code; do not guess.
- **Never commit personal data.** Read `.gitignore` before adding paths: it
  excludes live datadirs that contain third-party personal information. A secret
  can be rotated; other people's data, once published, cannot be withdrawn.

## Tests

Every suite is offline: no network, no database, no containers, no real data.
CI runs about a dozen of them (brain_core, eri-brain-api, eri-brain-ingest, brain-assist,
code-runner, the repo-level `tests/`, the dashboard's JS tests, Go, Kotlin ...).
The full list with the exact command of each is in
[docs/dev/testing-and-ci.md](docs/dev/testing-and-ci.md). The short version:

```bash
scripts/precheck.sh                 # the checks your diff can turn red, offline, in seconds
cd packages && python3 -m pytest brain_core -q
cd eri-brain-api && python3 -m pytest tests -q
cd brain-assist && python3 -m pytest tests -q
cd tests && PYTHONPATH=$PWD/../shared python3 -m pytest . -q
```

Anything new should be testable the same way. If a test needs a live service to
pass, it is testing the service, not the code.

## Security

If you find a vulnerability — anything touching identity, scope resolution, or
credential handling in particular — please report it privately through GitHub's
security advisory form rather than opening a public issue. See [`SECURITY.md`](SECURITY.md) for the
policy. Community standards are in [`CODE_OF_CONDUCT.md`](CODE_OF_CONDUCT.md).

## Licence of contributions

ERI is licensed under the **Mozilla Public License 2.0** ([LICENSE](LICENSE)).
There is nothing to sign: no sign-off line, no contributor agreement. By
submitting a contribution (a pull request, a patch, a translation) you offer it
under the same licence as the file it changes, **MPL-2.0** (inbound = outbound,
section 2 of the licence). You keep your copyright.

- Only submit what you wrote or what you may submit under MPL-2.0. If you used an
  AI tool, you are still the one answerable for the change: you must be able to
  explain and defend every line.
- Code from another project goes in with its own licence notice and an entry in
  [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md); it must be compatible with
  distribution under MPL-2.0 (permissive licences and MPL are; GPL/AGPL and
  source-available licences are not, ask first).
- Translations are contributions like any other: the same licence applies.
- A new file may carry another MPL-compatible licence if it says so in an SPDX
  line; a modified file stays under MPL-2.0. See [`docs/LICENSING.md`](docs/LICENSING.md).

A deeper explanation (what the file-level copyleft means in practice, where the
rationale comes from) is in [`docs/LICENSING.md`](docs/LICENSING.md) and
[`docs/legal/licensing-notes.md`](docs/legal/licensing-notes.md).

### SPDX header on new source files

Every first-party source file starts with `SPDX-License-Identifier: MPL-2.0`
(in the file's comment syntax, after any shebang). A new file that lacks it fails
CI; `python3 scripts/spdx-headers.py --fix` adds it, and
`python3 scripts/spdx-headers.py --changed` checks only what your branch touches. Files under another licence
keep their own notice and are left alone.

### Commit and pull-request hygiene (checked by CI)

The repository is public, so commit messages and the PR title/body stay public
for good. CI (`commit-hygiene`) fails a pull request when any of its commits, its
title or its body contains a Claude session link, or a `Co-Authored-By:`
trailer naming Claude or Anthropic; it also fails a commit by the repository
owner whose author, committer or trailer e-mail is not a GitHub noreply
address. A model or vendor name in `Assisted-by:` is only a warning. If an AI
helped, use exactly:

```
Assisted-by: AI
```

To fix a commit: `git commit --amend` (last one) or `git rebase -i` (reword
older ones), then `git push --force-with-lease` on your own PR branch. History
on `main` is never rewritten. For the PR text, edit it and re-run the job.

## The SPEC: one file per section

The contract between brain-assist and its clients lives in
[`docs/brain-assist/spec/`](docs/brain-assist/spec/), one file per numbered
section (`NNNN-slug.md`). To add a section:

```bash
python3 scripts/spec-new.py "short-slug"      # next free number (RESERVED on the remote, so nobody else gets it), from a template
$EDITOR docs/brain-assist/spec/NNNN-short-slug.md
python3 scripts/spec-sections.py              # the CI check
```

Do not edit `docs/brain-assist/SPEC.md` (a short entry point) and do not
commit an index (`--index` generates a git-ignored one). If CI says
**DUPLICATE NUMBER**, another PR took the same number: run
`python3 scripts/spec-renumber.py N`, review `git diff`, push. (A duplicate that
already reached `main` because two green PRs merged in a row: the later PR's
author, or the lead, runs `spec-renumber.py N --base <commit before that merge>`.)

**A branch that started before the split** and appended to the old monolithic
`SPEC.md` conflicts on that file. Recovery, in three steps:

1. `git fetch origin && git merge origin/main`, then keep main's entry point
   (`git checkout origin/main -- docs/brain-assist/SPEC.md`) and commit the merge;
2. `python3 scripts/spec-rescue.py` (`--dry-run` first if you like): it takes
   the sections your branch added or edited out of the old file in your history
   and writes them in the folder, with the next free number if yours is taken
   (and fixes your references);
3. `python3 scripts/spec-sections.py`, `git add docs/brain-assist`, commit, push.

Conflict markers left by step 2 in a section file (you and main both edited
it) must be resolved by hand; CI stays red until they are.

Two notes on the map, because the names mislead:

- `apps/brain-android/` is the root of the whole Kotlin Multiplatform build, not only of Android: besides the Android
  apps it holds the shared `core/` and the iOS shells `app-ios-*` (Swift). One Gradle build, one folder.
- `shared/` and `packages/brain_core/` are not the same thing. `packages/brain_core/` is the Python library that the
  services import (installed into their images). `shared/` is a handful of small modules that are copied
  into several images because the services must not depend on each other, plus fixtures read by Python, JavaScript
  and Kotlin.

## CI cost: light on every push, heavy once

**Before you push, run `scripts/precheck.sh`.** It runs, in seconds and offline,
only the checks your change can turn red (lint, i18n, SPEC numbers, privacy-guard,
the touched tests, conflicts with `origin/main`); `--fast` and `--all` are the
shorter and the longer variants. A red CI run costs everyone queue time.

A **draft** PR runs only the light checks. A PR that is **not a draft** runs the
full CI (tests, images, the touched Android apps, the path-scoped install smoke and
iOS compile) on every push, and a new push cancels the previous run; `Checks result`
is red unless that full run passed, so it is the required check. Keep work in
progress as a draft and mark it ready (`gh pr ready <N>`) when it should be judged.
The label `ci:full` is no longer needed (it is accepted and does nothing). A
docs-only PR has nothing heavy to run. One feature is one pull request (many
commits are fine), merged one at a time. A pull request from a fork runs the same
set on GitHub-hosted runners with a read-only token and no secrets, after GitHub's
approval for outside collaborators.
Details: [`docs/dev/ci-policy.md`](docs/dev/ci-policy.md).

## Pull requests

Small and focused beats large and complete. Explain what you changed and why in
the description; if it is a behaviour change, say what the old behaviour was.
