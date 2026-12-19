# Pinned versions

**Rule:** nothing that an image build or a CI run installs may float. A
rebuild of an unchanged commit must produce the same software.

Why: an unpinned dependency breaks production at the worst moment. A
Dockerfile that runs an unversioned `npm install` silently picks up a new
upstream release on a routine rebuild (one that, say, starts its worker
differently), and nobody notices until the container is next recreated. The fix for that one
service was a version pin. This page covers the rest of the repository, and
`.github/scripts/pin-check.py` (CI job «Pinned versions») stops a new
floating version from being merged.

Updates still happen, but on purpose: in a PR that changes a pin, goes through
CI, and can be reverted. See [Keeping pins fresh](#keeping-pins-fresh).

## What is pinned, and how

| What | Pinned as | Where | Bump |
|---|---|---|---|
| Docker base images | `repo:<exact version>@sha256:<digest>` | every `FROM` | change tag **and** digest (`docker buildx imagetools inspect repo:tag`) |
| Python dependencies of an image | `requirements.lock`: exact versions + sha256 hashes, installed with `pip install --require-hashes` | next to each service's `requirements.txt` | `scripts/lock-requirements.sh` (below) |
| Python test dependencies (CI) | `.github/requirements-ci.lock` (hashes, valid for 3.14) | `checks.yml` | `scripts/lock-requirements.sh .github` |
| Real-Postgres tests (CI) | `tests-realdb/requirements.lock` (hashes, resolved for Python 3.12: `pgserver` has no wheels for newer interpreters) | `realdb.yml` | `scripts/lock-requirements.sh tests-realdb` |
| Headless-browser smoke test (CI) | `.github/requirements-smoke.lock` (only Playwright, kept out of the CI test lock: browser-agent tests `importorskip` it and would try to launch a Chromium the test job does not install) | `tests.yml` job `settings-smoke` | `scripts/lock-requirements.sh .github` |
| Global npm CLI with no dependencies of its own (codegraph) | `npm install -g name@x.y.z` (`ARG …_VERSION`) | Dockerfile | change the ARG |
| npm tools with a dependency tree (Pi, OpenSpec in `code-sandbox`) | `package.json` (exact) + `package-lock.json` (whole tree, integrity hashes), installed with `npm ci` | `code-sandbox/tools/` | edit `package.json`, `npm install --package-lock-only`, commit both |
| Downloaded binaries (himalaya in brain-assist, sherpa-onnx AAR in Android) | versioned URL + sha256 verified in the build | Dockerfile / `build.gradle.kts` | change version and checksum together |
| Go modules (wa-bridge) | `go.mod` + `go.sum` | `wa-bridge/` | `go get …@vX`, `go mod tidy` |
| Android libraries | `gradle/libs.versions.toml` (no `+`, no `latest.*`) | `apps/brain-android/` | edit the catalog |
| Gradle itself | wrapper `distributionUrl` + `distributionSha256Sum` | `gradle-wrapper.properties` | `./gradlew wrapper --gradle-version X --gradle-distribution-sha256-sum …` |
| GitHub Actions | `uses: owner/action@<40-char commit sha> # vX.Y.Z` | workflows | new SHA + tag comment (`gh api repos/<owner>/<action>/commits/<tag> -q .sha`) |
| Tools fetched by actions | explicit versions (`GITLEAKS_VERSION`, `ruff==…`) | workflows | edit the value |
| Runner image fallback | `ubuntu-24.04`, never `ubuntu-latest` | `runs-on` | edit |
| Third-party images in `docker-compose.yml` | exact version tag (e.g. `pgvector/pgvector:0.8.2-pg16-bookworm`) | compose | edit; Diun reports new tags |

### `requirements.txt` and `requirements.lock`

- `requirements.txt` holds **intent**: what the code needs, as ranges
  (`fastapi>=0.111,<1`). Edit this file by hand. The licence check reads its
  names.
- `requirements.lock` is **generated**. It lists every package, transitive
  dependencies included, with an exact version and the sha256 of every
  published file. The image installs only this file. With `--require-hashes`,
  pip refuses any package or file that is not in it.

```bash
./scripts/lock-requirements.sh                    # all locks; keeps current pins, resolves only what changed
./scripts/lock-requirements.sh eri-brain-api           # one service
UPGRADE=httpx ./scripts/lock-requirements.sh      # deliberately bump one package (comma-separated list)
UPGRADE=all ./scripts/lock-requirements.sh        # re-resolve everything to the newest allowed
```

The script runs `uv pip compile` in a container that is itself pinned by
digest, so you only need Docker. The existing lock is uv's starting
preference: a package moves only if `requirements.txt` no longer allows its
pinned version, or if you ask for it with `UPGRADE`. Each lock is resolved for
the **exact** Python version of its base image (3.14.8), because some
packages declare `requires-python >= 3.x.y`. When you bump a base image,
update `TARGETS` in the script too. The Python minor is capped in
`renovate.json` (`allowedVersions` on the `python` images): moving to a new
minor is a deliberate PR, made only once every lock has wheels for it (the
slim images have no compiler).

A new Python service gets a line in `TARGETS`. Its Dockerfile then copies and
installs `requirements.lock`, and its entry in `.github/images.json` lists the
`.lock`, not the `.txt`.

CI fails («Pinned versions») when a lock no longer satisfies its
`requirements.txt`. For example, if you add a package to the `.txt` and forget
the lock, the build would not install it.

### What is deliberately *not* pinned (and why)

- **`apt-get install` / `apk add` packages** (curl, libgomp1, libreoffice,
  ffmpeg, git, openssh-client, gettext, tzdata…). Debian and Alpine repos
  keep only the current build of each package in a stable release, so an
  apt version pin fails the build as soon as a security update ships. The
  base image digest already fixes the distribution release (bookworm/trixie,
  Alpine 3.22/3.24). Updates inside a stable release are security and bug
  fixes only. If one of these packages ever breaks us, the answer is
  `snapshot.debian.org` for that image, not a version pin.
- **`sdkmanager "platform-tools"`** (Android CI). sdkmanager cannot install a
  specific platform-tools version, and it only provides `adb`, which the build
  does not use. `platforms;android-36` and `build-tools;36.0.0` are pinned
  (36.0.0 is the minimum Android Gradle Plugin 9 accepts).
- **This project's own images in `docker-compose.yml`** (`${SB_TAG:-latest}`).
  `SB_TAG` is the release selector. The compose file explains how to set it to
  an immutable `sha-<commit>` for any install that restarts by itself.
- **`INGEST_EXTRAS`** (eri-brain-ingest build arg). Empty in published images. The
  operator who opts in chooses the packages, and the Dockerfile comment shows
  them pinned.
- **Toolchain minor versions in CI** (`python-version: "3.14"`,
  `node-version: "22"`, `go-version-file`). These match the production
  runtime line. GitHub's installers do not publish every patch release for
  every runner, and a patch release of the interpreter has never been our
  failure mode. The images, which are what runs in production, pin the exact
  patch.

The allow-listed exceptions that the check sees are in
`.github/pin-allowlist.txt`, each one with its reason:

```
path glob | rule | regex on the line | reason
```

An entry that no longer matches anything produces a warning. Delete it.

## The check

```bash
python3 .github/scripts/pin-check.py          # what CI runs (standard library only)
python3 .github/scripts/pin-check.py --list   # also prints the allow-listed hits
```

| Rule | Fails on |
|---|---|
| `from-unpinned` | a `FROM` without an exact version tag and an `@sha256` digest (build stages excepted) |
| `pip-requirements`, `pip-unpinned`, `pip-variable` | `pip install -r requirements.txt` (use the `.lock`), `pip install x` without `==`, a package list from a variable |
| `npm-unpinned`, `npm-no-lock`, `npm-lock-*` | `npm install x` without an exact `@x.y.z`, `npm install` without packages (use `npm ci`), a lockfile that does not match its `package.json` or lacks integrity hashes |
| `curl-pipe-sh`, `go-install-latest`, `release-latest`, `git-clone-branch` | installers that fetch "whatever is current" |
| `action-unpinned`, `runner-latest`, `tool-latest` | `uses:` by tag or branch, `runs-on: *-latest`, a tool version `latest` |
| `image-floating` | `image:` (compose files and docs) with no tag, `latest`, or a tag without a version (`pg16`, `8-alpine`, `main`) |
| `gradle-dynamic`, `gradle-wrapper-sha` | `+` / `latest.release` versions, a wrapper without a checksum |
| `lock-stale`, `lock-unhashed`, `lock-missing`, `lock-orphan` | a `requirements.lock` out of step with its inputs, or not generated by the script |

## Keeping pins fresh

Pinning trades silent drift for deliberate updates, so updates need a
routine. Diun reports new tags of the images that run in production (the
dashboard's «Aggiornamenti» view). For this repository, **Renovate** opens the
update PRs once a week.

### How it runs

`.github/workflows/renovate.yml`, on the runner named by the repository
variable `CI_RUNNER` (default the GitHub-hosted `ubuntu-24.04`), every Monday at 03:00 UTC, or by hand from the Actions
tab (*Run workflow*, optionally with `log_level: debug`). It has two jobs:

| Job | Does | PRs |
|---|---|---|
| `renovate` | Self-hosted Renovate (`renovatebot/github-action`, pinned by SHA; Renovate's own image pinned by tag and digest) with the config in `renovate.json` | one per group: **base images** (`FROM`, compose `image:`, the uv image of the lock script), **GitHub Actions** (SHA + `# vX.Y.Z` comment, Renovate itself), **Android (Gradle)** (catalog + wrapper), **npm tools** (`code-sandbox/tools`, `ARG CODEGRAPH_VERSION`), **wa-bridge (Go)** |
| `python-locks` | `UPGRADE=all scripts/lock-requirements.sh` with uv installed natively (`UV_NATIVE=1`, same uv version as the script's pinned image) | «chore(deps): refresh Python locks», branch `renovate/python-locks`, force-pushed each week |

Rules in `renovate.json`:

- Nothing merges automatically (`automerge: false`). Every update is a normal
  PR: CI builds the image, runs the tests, and the owner merges, or doesn't.
- Major updates are not opened until they are ticked in the **Dependency
  Dashboard** issue. Postgres and pgvector majors are disabled (a data
  migration, never a routine bump).
- Renovate's Python managers are off: the locks belong to the script.
- The cadence is the workflow's cron, not a Renovate `schedule`, so a manual
  run works on any day.

Both jobs run only from `main`, on `schedule` or `workflow_dispatch`. No pull
request code ever runs with the token (AGENTS.md: a self-hosted runner must
not run untrusted PR code).

### The token (`RENOVATE_TOKEN`)

PRs opened with the workflow's `GITHUB_TOKEN` do not trigger other workflows,
so CI would never run on them. Renovate therefore uses a **fine-grained
personal access token** limited to this repository, stored as the repository
secret `RENOVATE_TOKEN`:

1. GitHub → Settings → Developer settings → Personal access tokens →
   Fine-grained tokens → *Generate new token*.
2. Name `renovate-eri`, expiration 1 year (calendar a reminder),
   resource owner `enricof64`, *Only select repositories* →
   `eri`.
3. Repository permissions: **Contents** read and write, **Pull requests** read
   and write, **Issues** read and write (Dependency Dashboard),
   **Workflows** read and write (to bump `uses:` lines), **Commit statuses**
   read-only. Metadata read-only is added automatically.
4. Store it: `gh secret set RENOVATE_TOKEN -R enricof64/eri`
   (paste the token at the prompt), or Settings → Secrets and variables →
   Actions → *New repository secret*.
5. Actions → Renovate → *Run workflow* once. The first run opens the
   Dependency Dashboard issue and the first PRs.

Without the secret the workflow fails at its first step with a message that
points here. When the token expires, repeat steps 1–4.
