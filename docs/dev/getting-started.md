# Getting started: a development environment that works

This page gets you from a fresh clone to a green local test run, for the part
of ERI you want to change. It assumes you have read nothing else; the other
guides in [`docs/dev/`](README.md) go deeper. Commands were taken from
[`AGENTS.md`](../../AGENTS.md), `.github/workflows/tests.yml`,
`.github/workflows/checks.yml` and [testing-and-ci.md](testing-and-ci.md); if
CI and this page disagree, CI wins, and the page needs a fix.

The map of the project is [`docs/ARCHITECTURE.md`](../ARCHITECTURE.md). Ideas
for a first change: [good-first-issues.md](good-first-issues.md).

## 1. What you need, by what you want to touch

You almost never need everything. Pick your row.

| You want to change | Install | You do **not** need |
|---|---|---|
| Documentation, spec sections, translations | `git`, Python 3 (for the spec scripts), Node 22 (for the i18n scripts) | Docker, a model, a GPU |
| The Python server (brain-assist, mem0-api, eri-rag-api, tools servers, `brain_core`) | `git`, **Python 3.14**, pip | Docker, PostgreSQL, a model: tests are offline |
| The web dashboard (`mem0-dashboard/`) | `git`, **Node 22** | `npm install`: there is no `package.json` there |
| The `eri` CLI / QuERI (`eri-pi/`) | `git`, **Node >= 22.19** and npm | Docker, a server |
| The Android apps | `git`, **JDK 17**, Android SDK with `platforms;android-36` and `build-tools;36.0.0`, a lot of RAM and disk | Android Studio is optional |
| The iOS apps | a Mac, **Xcode 26**, JDK 17, Ruby (project generation), plus everything for Android's shared `core` | an Apple Developer account for compile-only work |
| The desktop shell (`apps/eri-desktop/`) | Rust >= 1.85 and the [Tauri prerequisites](https://v2.tauri.app/start/prerequisites/) | Node project: the UI is plain HTML |
| `wa-bridge` | Go (the version in `wa-bridge/go.mod`) | |
| A whole running instance | Docker with the compose plugin >= 2.24, 6 GB RAM for Docker, ~15 GB disk, an OpenAI-compatible model endpoint | a GPU (a cloud-only model works) |

Python 3.14 matters: production images are built from 3.14 and CI runs only on
3.14 (`tests.yml`). Older Python may import fine and fail on a detail. Use
[`uv`](https://docs.astral.sh/uv/) or `pyenv` if your system Python is older.

## 2. Clone and one-time setup

```bash
git clone <your fork of the repository> eri
cd eri
git remote add upstream <the main repository>   # to rebase on its main
```

Python (a virtualenv outside the repo tree is fine):

```bash
python3.14 -m venv .venv && . .venv/bin/activate
pip install --require-hashes -r .github/requirements-ci.lock   # test dependencies, hash-pinned
pip install ruff==0.14.2                                       # the pinned linter
```

`.github/requirements-ci.lock` is generated from `requirements-ci.txt`; do not
edit the lock by hand (`scripts/lock-requirements.sh .github`).

Git hooks: ERI's **privacy-guard** is a machine-wide tool; the maintainers use
it through global hooks. You do not need it installed to contribute, but CI
runs the generic rules and `scripts/precheck.sh` runs them for you (section 4).

## 3. Run the tests of the part you touched

All suites are **offline**: no network, no database, no containers, no real
data. If a test of yours needs a live service, it is testing the service, not
the code. Each Python suite runs **from its own directory**.

### Server (Python)

```bash
(cd packages && python -m pytest brain_core -q)                       # shared library
(cd tests && PYTHONPATH=$PWD/../shared python -m pytest . -q)         # repo-level rules, shared/
(cd mem0-ingest && python -m pytest . -q)
(cd eri-rag-api && python -m pytest . -q)
(cd brain-assist && python -m pytest tests -q)                        # the big one: thousands of tests
(cd mem0-api && python -m pytest tests -q)
(cd code-runner && python -m pytest tests -q)
```

Same shape for `code-docker-proxy`, `chef-agent`, `finance-agent`,
`health-agent`, `agentmemory-gateway`, `noop-bridge`, `browser-agent`,
`mem0-mcp`, `eri-coding-mcp`: `cd <dir> && python -m pytest tests -q`.
Run one file or one test while you work: `python -m pytest tests/test_x.py -q -k name`.

Lint (what CI runs):

```bash
ruff check --config .github/ruff.toml .
```

The ruff config selects only rules that catch real bugs (undefined names, broken
format strings), not style.

### Web dashboard

No build, no install:

```bash
node scripts/i18n-lint.mjs
node scripts/ui-lint.mjs                       # ratchets: counts may only go down
TZ=UTC node --test mem0-dashboard/tests/*.test.mjs
```

To see your change in a browser you need the stack running (section 6); the
files are served as they are.

### `eri` CLI and QuERI

```bash
cd eri-pi
npm ci
npm run lint        # tsc
npm test            # builds, then runs node:test over the compiled tests
```

### Go bridge

```bash
cd wa-bridge && test -z "$(gofmt -l .)" && go vet ./... && go test ./... -count=1
```

### Android

From `apps/brain-android/` (the app list and exact task sets are in
`.github/android-apps.json`; [android.md](android.md) has the table):

```bash
./gradlew --no-daemon :core:model:testDebugUnitTest :core:network:testDebugUnitTest \
  :core:assist:testDebugUnitTest :core:onboarding:testDebugUnitTest \
  :<app>:testDebugUnitTest :<app>:lintDebug :<app>:assembleDebug
# <app> = androidApp | app-chat | app-notes | app-tasks
```

Set `ANDROID_HOME` **and** `ANDROID_SDK_ROOT`. A first run downloads a lot and
is slow; do not run two Gradle builds at once on a small machine. A change to
`core/*`, `build-logic/` or `gradle/` affects every app. Rules worth knowing
before you start: `commonMain` modules are platform-free; no hard-coded server
URL, name or application id (they come from Gradle properties); no Firebase;
strings go in `values/strings.xml` **and** `values-it/strings.xml`.

### iOS and desktop

Compiling iOS needs a Mac with Xcode 26: follow
[ios-mac-verification.md](ios-mac-verification.md) (script
`scripts/ios-verify-all.sh`) and [ios-build-ci.md](ios-build-ci.md). The Xcode
project is generated by `apps/brain-ios/generate-xcodeproj.rb`; do not commit
a hand-edited project. Desktop: `cd apps/eri-desktop/src-tauri && cargo test --locked`
([README](../../apps/eri-desktop/README.md)). Neither runs on a pull request
in CI, so say in your PR what you actually built and ran.

## 4. Before you push: `scripts/precheck.sh`

```bash
git fetch upstream            # (origin, if you work in the main repository)
scripts/precheck.sh           # the checks your diff can break, cheapest first
scripts/precheck.sh --fast    # seconds only
scripts/precheck.sh --all     # everything
scripts/precheck.sh --list    # what it would run
```

It diffs `HEAD` against `origin/main` as last fetched, runs offline and needs no
model. It covers: conflicts with main, commit hygiene, SPEC numbers, prompt
language, runner guard, pins, licences, the migrations gate, i18n, ui-lint,
ruff, a port of the Android hard-coded-strings ratchet, privacy-guard (generic
rules), dashboard tests, and the pytest files for the sources you touched.
Exit 0: push. Exit 1: fix first. A `skip` line means a tool was missing, **not**
that the check passed. It does not run Gradle or build images; CI does. Details:
[ci-policy.md](ci-policy.md#before-you-push-scriptsprecheck-sh).

## 5. Your pull request, as seen from a fork

1. **Branch, commit, sign off.** `git commit -s` on every commit (section 7).
   Conventional Commits style: `fix(brain-assist): ...`, `docs: ...`. Mention a
   SPEC section number when there is one. Keep PRs small and focused.
2. **Rebase on the main repository's `main`**, run `scripts/precheck.sh`, push to
   your fork, open the PR. Fill in the template: what changed, why, and what
   the old behaviour was. Keep "compiles", "tests pass" and "I ran it" apart.
3. **What runs on your PR.** The *light* set: gates (gitleaks, licences, pinned
   versions, DCO and commit hygiene, SPEC folder, runner guard, migrations gate),
   lint and the dashboard tests when relevant, and privacy-guard (generic
   rules). The *heavy* set (Python/Go/eri-pi suites, image builds, Android) does
   not run on every push.
4. **Why some things are manual.**
   - Heavy CI runs only with the `ci:full` label or when a draft PR is marked
     ready. Labels need write access, so for a PR from a fork a **maintainer**
     adds `ci:full` after a quick review. Ask in the PR if it is waiting.
   - Fork PRs run with a read-only token and on GitHub-hosted runners (a guard
     in every `runs-on` forces it; `pull_request_target` is forbidden). They cannot
     publish images or write commit statuses; some jobs only warn.
   - The **merge train** (`scripts/merge-train.py`) batches ready PRs from the
     main repository into one full CI on the merged tree and never takes forks.
     A maintainer merges an accepted fork PR by hand once its full CI is green.
   - iOS, desktop and per-app Android workflows are manual (`workflow_dispatch`)
     because of runner cost.
   - A docs-only PR costs about two minutes of CI.
5. **If CI is red,** read the job summary: each failing job writes what broke
   and the local command to reproduce it. Fix the cause and push; do not ask for
   a rerun of a red job. A new push cancels the previous run.

More: [ci-policy.md](ci-policy.md), [testing-and-ci.md](testing-and-ci.md).

## 6. Running the whole stack (only if you need it)

You rarely do, because tests are offline. When you do:

```bash
cp .env.example .env     # fill the required block: Postgres, tokens, LLM_BASE_URL, LLM_MODEL, EMBED_MODEL
docker compose up -d     # dashboard on http://localhost:8769
```

For a code change to show without rebuilding images, add the dev overlay
(`docker-compose.dev.yml`, which bind-mounts the source over the published
image); read its header first: with it, `docker inspect` shows an image tag
that does not match the running code. Optional parts sit behind profiles
(`auth`, `chef`, `finance`, `health`, `browser`, ...); ERI Code is a separate
overlay (`docker-compose.code.yml`). Install and platform notes:
[`docs/install/quickstart.md`](../install/quickstart.md), [deploy.md](deploy.md).
Never point a development stack at data you care about.

## 7. DCO: `Signed-off-by`

Every commit needs a sign-off. It says you wrote the work or may submit it
under the project's licence (AGPL-3.0-only), per the [DCO](../../DCO).

```bash
git commit -s -m "fix(rag): ..."            # adds: Signed-off-by: Your Name <alice@example.com>
git rebase --signoff origin/main            # sign commits you already made
```

Use your real name and the e-mail of the commit author. CI (`dco-check`)
fails the PR otherwise. The sign-off also grants the maintainers the licence
described in [CONTRIBUTING.md](../../CONTRIBUTING.md#licence-of-contributions-sign-off-dco-and-grant);
if you cannot agree to that, say so in the PR instead of signing.

Also checked, because commit messages and PR text become public for good: no
Claude session link, no `Co-Authored-By:` trailer naming Claude or Anthropic. If
an AI tool helped, declare it with exactly `Assisted-by: AI`. You remain
responsible for every line.

## 8. "No personal data": the rule and the guard

ERI is a personal-memory system, so its developers' machines are full of real
people's data. **None of it may enter the repository**: not in code, tests,
fixtures, docs, commit messages or PR text, not even as "just an example".

Use invented values that *look* invented:

| Instead of a real... | Use |
|---|---|
| person | Alice, Bob, Carol; organisations Acme Care, Example Corp |
| e-mail / domain | `alice@example.com`, `*.example`, `*.test` |
| phone number | `+1 555 0100`; the French fiction range `06 39 98 xx xx`; `+39 000 ...` |
| LAN IP | RFC 5737 documentation addresses: `192.0.2.x`, `198.51.100.x`, `203.0.113.x` |
| WhatsApp id | `1234567890@g.us`, `5550100000@s.whatsapp.net` |
| coordinates | a public landmark, or at most 2 to 3 decimals |
| birth date | `1990-01-01` on Alice |

**What privacy-guard blocks** (generic rules, which also run in CI on every PR;
`docs/dev/privacy-guard.md` has the full table):

- `private-ip`: a private or CGNAT address of a real network (a literal address
  in the `192.168.x.y`, `10.x.y.z`, `172.16-31.x.y` or `100.64-127.x.y` ranges);
  CIDR ranges and RFC 5737 addresses pass;
- `email`: a real-looking address (a personal webmail address); `example.*`, `*.test`,
  `noreply` pass;
- `phone`: international or national numbers that do not look fictional;
- `whatsapp-jid`: ten or more real-looking digits before `@g.us` or
  `@s.whatsapp.net`;
- `coordinates`: a latitude/longitude pair with four or more decimals;
- `host-path`: absolute paths of a real server's storage layout;
- `birthdate`: a date next to a word like *birthday* or *born* and a name;
- gitleaks: anything shaped like a secret.

A finding prints `file:line` and the rule, never the value. If it fires on an
obviously invented value, change the value to one of the forms above; only if
that is impossible add `privacy-guard: allow` in a comment on that line and say
why in the PR. **Never** bypass hooks (`--no-verify`) and never put a real value
in an allowlist. If you leaked a real secret, **rotate it**: deleting the commit
is not enough. Vulnerabilities: report privately, see
[`SECURITY.md`](../../SECURITY.md).

## 9. When you get stuck

- A hard rule you do not understand (multi-user, approvals, SSRF): read
  [security.md](security.md); each rule has a reason.
- Where does X live? [`docs/ARCHITECTURE.md`](../ARCHITECTURE.md) and, for the
  contract, `python3 scripts/spec-sections.py --find N` (the file of `SPEC §N`).
- Ask in the pull request or in the issue you picked (GitHub Discussions are off
  at the start); a maintainer will answer or point you to someone. Say what you tried and the exact command and output.
