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

You do not need Git to translate ERI. Once the repository is public, the
translation tool (Weblate) will be linked here; until then, edit the files
directly. How it works, in short:

- **Where the strings live.** `i18n/src/<lang>/<domain>.json` (see
  [`i18n/README.md`](i18n/README.md)). Today the web dashboard still reads
  `mem0-dashboard/locales/*.json`, which stay in sync with it.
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
  the DCO and **AGPL-3.0-only** (see below), and you confirm it is your own work.
  Weblate commits carry no `Signed-off-by`; this sentence is the sign-off for them.
- **Check before a pull request:** `node scripts/i18n-check.mjs` and
  `node scripts/i18n-lint.mjs`.

## Repository map

One repository, one folder per part. The long version, with the files that matter and the reason for each choice, is
[`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md); this is the one-screen index of the top level.

| Folder | What it is |
|---|---|
| `brain-assist/` | The assistant: chat, agents, tools, voice, skills, mail and channels (the OpenAI-compatible API) |
| `mem0-api/` | The REST API of the Second Brain: people, tokens, scopes, memories, journal, notes, projects |
| `mem0-ingest/` | Scheduled import of every connected service into search and memory |
| `mem0-mcp/`, `eri-coding-mcp/` | The two MCP servers: personal memory, and coding sessions with the code graph |
| `eri-rag-api/` | Document search: chunking, vector + full-text search, reranking |
| `mem0-dashboard/` | The web dashboard (served as static files, no build step) |
| `packages/` | Shared Python library `brain_core`: auth, scopes, connectors (one file per service), migrations, retrieval |
| `shared/` | Small modules copied into several images, and fixtures read by Python, JavaScript and Kotlin |
| `apps/` | Clients: Kotlin Multiplatform Android and shared core, iOS shells (Swift), desktop shells (Tauri) |
| `eri-pi/` | TypeScript workspace: the ERI layer on the Pi agent engine, and the `eri` command line (QuERI) |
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
- **Never commit personal data.** Read `.gitignore` before adding paths: it
  excludes live datadirs that contain third-party personal information. A secret
  can be rotated; other people's data, once published, cannot be withdrawn.

## Tests

Every suite is offline: no network, no database, no containers, no real data.
CI runs about a dozen of them (brain_core, mem0-api, mem0-ingest, brain-assist,
code-runner, the repo-level `tests/`, the dashboard's JS tests, Go, Kotlin ...).
The full list with the exact command of each is in
[docs/dev/testing-and-ci.md](docs/dev/testing-and-ci.md). The short version:

```bash
scripts/precheck.sh                 # the checks your diff can turn red, offline, in seconds
cd packages && python3 -m pytest brain_core -q
cd mem0-api && python3 -m pytest tests -q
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

## Licence of contributions: sign-off (DCO) and grant

ERI is licensed under the **AGPL-3.0-only** ([LICENSE](LICENSE)). Contributions
are accepted on these terms: a `Signed-off-by` line on every commit and, for
contributors outside the project, the one-page CLA (point 5).

1. **Sign off every commit** with `git commit -s` (it appends
   `Signed-off-by: Your Name <your@email>`; for commits you already made,
   `git rebase --signoff main`). The sign-off means you agree to the
   [Developer Certificate of Origin 1.1](DCO): the work is yours to submit, or
   you got it under a compatible open-source licence. Use your real name and the
   e-mail of the commit author. CI checks it (pull requests from the repository
   owner and bots are exempt).
2. **Your contribution is licensed under AGPL-3.0-only**, like the rest of ERI.
   You keep your copyright.
3. **Grant.** By signing off you also grant the copyright holder named in
   [NOTICE](NOTICE), their successors and the people they license (together,
   "the maintainers and their licensees") a perpetual, worldwide, non-exclusive, irrevocable,
   royalty-free licence, including a patent licence for the patents you can
   license that your contribution necessarily infringes, to use, reproduce,
   modify, sublicense and distribute your contribution as part of ERI (a)
   **in the apps, through app stores** (Apple App Store, Google Play, F-Droid
   and others), under the additional terms those stores require, and (b)
   **under other licences, including commercial ones**. This is in addition to
   the AGPL grant of point 2, not instead of it: what is published under the
   AGPL stays available under the AGPL.
   The [CLA](docs/legal/CLA.md) restates this grant in plain words (points 2 and 3).
4. **If you cannot agree to point 3** (for example your employer's rules), do
   not sign off, and tell us in the pull request. We will then decline the
   change or rewrite it ourselves; the CI check will stay red for that pull
   request and a maintainer can override it for this reason.
5. **Contributor licence agreement (CLA).** Anyone outside the project agrees
   once to the one-page [CLA](docs/legal/CLA.md) (you keep your copyright). It
   adds to the DCO and the grant of point 3 (it does not replace them) and adds
   the Maintainer's promise that your contribution stays open source. See [How to sign the CLA](#how-to-sign-the-cla).

### How to sign the CLA

1. Read [`docs/legal/CLA.md`](docs/legal/CLA.md).
2. On your pull request, write a comment with exactly this line:
   `I have read the CLA and agree` (or tick the same line in the pull request text).
3. If the `cla-check` step is already red, re-run the failed check: it reads the comments again.

It is asked once per person and CLA version; a maintainer records your GitHub
login, the date and the version in `.github/cla-signers.json` (nothing else).
The repository owner, bots and maintainers do not need to sign. If you cannot
agree (for example your employer's rules), tell us in the pull request.

What the sign-off does *not* do: it is not a transfer of copyright, and it does
not cover code you did not write. If you used an AI tool, you are still the one
certifying the DCO: you must be able to explain and defend every line.

A deeper explanation (why the grant exists, which projects do the same, the
risks) is in [`docs/legal/licensing-notes.md`](docs/legal/licensing-notes.md).
Running a modified ERI for others over a network has its own duty under the
AGPL: see the same note.

### SPDX header on new source files

Every first-party source file starts with `SPDX-License-Identifier: AGPL-3.0-only`
(in the file's comment syntax, after any shebang). A new file that lacks it fails
CI; `python3 scripts/spdx-headers.py --fix` adds it. Files under another licence
keep their own notice and are left alone.

### Commit and pull-request hygiene (checked by CI)

The repository is public, so commit messages and the PR title/body stay public
for good. CI (`dco-check`) fails a pull request when any of its commits, its
title or its body contains a Claude session link, or a `Co-Authored-By:`
trailer naming Claude or Anthropic; it also fails a commit by the repository
owner whose author, committer or trailer e-mail is not a GitHub noreply
address. A model or vendor name in `Assisted-by:` is only a warning. Use exactly:

```
Signed-off-by: Your Name <your@email>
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

A push to a PR runs only the light checks. Tests, images and the Android build
run when the PR has the label `ci:full` (add it with
`gh pr edit <N> --add-label ci:full` when the branch is ready; it then reruns on
each later push) or at `ready_for_review`. The commit status `Full CI` stays
pending ("full CI not requested") until then; merge only when it is green.
One feature is one pull request (many commits are fine), merged one at a time:
the label is added once, when the branch is ready, and the merge waits for a
green `Full CI`. A pull request from a fork never enters automatically: a
maintainer adds `ci:full` after a quick review.
Details: [`docs/dev/ci-policy.md`](docs/dev/ci-policy.md).

## Pull requests

Small and focused beats large and complete. Explain what you changed and why in
the description; if it is a behaviour change, say what the old behaviour was.
