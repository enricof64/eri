# CI policy: light on every push, heavy once

## Current policy (2026-12-01): one feature, one pull request, one at a time

- **One feature = one pull request**, even with many commits. Pull requests are
  merged **one at a time**; no batching.
- **Classic CI.** Every push runs only the light checks (gates, lint, privacy,
  path-scoped extras). When the branch is ready, `ci:full` is added **once**
  (or the draft is marked ready); the heavy set (tests, images, Android) then
  runs. Merge only when `Full CI` is green.
- **Heavy once.** Heavy jobs cost real minutes, which is why a push must not
  trigger them and why nobody adds the label twice. The repository is public
  since the switch of `docs/dev/going-public.md`: the runner variables
  (`CI_RUNNER*`) are gone and the jobs run on GitHub-hosted runners, in
  parallel. (Some measurements and notes below were taken on the earlier
  single self-hosted runner and the host build lock; they are kept as history.)
- **Pull requests from forks never enter the heavy CI automatically.** They run
  the light checks (after GitHub's approval for outside collaborators) on
  GitHub-hosted runners with a read-only token and no secrets. A maintainer
  reviews the diff quickly, adds `ci:full`, and merges by hand once `Full CI` is
  green. The `main` ruleset requires only `Checks result` and `Privacy guard`
  (`scripts/public-launch.sh`): on a fork PR the token is read-only, so the
  `Full CI` status can never be written there and cannot be a required check.
- Before every push: `scripts/precheck.sh` (next section).

**History: the merge train.** On 2026-11-30 a "merge train" was tried (a script
that squashed 1..N ready PRs into a temporary branch, ran one full CI on the
merged tree, then merged them). It was removed on 2026-12-01: with a single
runner and a fragile host, a red batch cost a bisect of extra heavy runs, the
batching hid which PR broke what, and "one feature, one PR" is simpler to
review and to revert. The scripts and workflow are gone; SPEC §774 keeps the
design as history.

## Before you push: `scripts/precheck.sh`

Every red PR run costs runner minutes and a queue slot, and most of the recent ones
were something a local check catches in seconds (i18n lint on a dynamic key, ruff, a
duplicate SPEC number, privacy-guard, the Android hard-coded-string ratchet, a
conflict with `main`). So, **before every push**:

```
scripts/precheck.sh            # the checks the files you touched can break, cheapest first
scripts/precheck.sh --fast     # only the ones that take seconds (no pytest, no tsc)
scripts/precheck.sh --all      # everything, whatever you touched; whole suites of touched dirs
scripts/precheck.sh --list     # what it would run
```

It diffs `HEAD` against `origin/main` (as last fetched: `git fetch` first if you want a
fresh conflict check) plus your uncommitted files, needs no network and starts no
model, prints one line per check and at most a dozen lines of any failure, and exits
0 (push), 1 (a check failed) or 2 (cannot run). A `skip` means the tool or script was
missing, never a pass. Covered: conflict with `origin/main` (`git merge-tree`, names
the files), commit hygiene (session link, `Co-Authored-By`, personal e-mail),
SPEC sections, prompt-language, runner-guard, pin-check, licence-check, spdx-headers, migrations
gate, i18n-lint / roundtrip / check, ui-lint, ruff, a port of the Android
`NoHardCodedStringsTest` ratchet (no Gradle needed), privacy-guard (the engine and
config as on the base, like CI; without gitleaks the secrets scan is left to CI),
the dashboard node tests (with `TZ=UTC`, like the runners), touched pytest files and
the `test_<module>.py` of touched sources, `eri-pi` tsc when `node_modules` exists.
Not covered: Gradle tests, images, whole suites (use `--all`), gitleaks without the
binary. It does not replace CI and changes no workflow. Tests: `tests/test_precheck.py`.


## Images and releases, in short

- **Image tags.** PR (same repository): `pr-<N>` and `sha-<7>`. Push to `main`: the touched
  services get `sha-<7>` and `dev` (a retag of the PR image when its paths match, else a rebuild).
  `latest` no longer follows `main` (since 2026-12-18): it moves only on a plain stable `vX.Y.Z` tag,
  which builds `X.Y.Z`, `X.Y` and `X`. Until the first stable `v*` tag exists, `latest` stays where it
  was. `sha-<7>` is the only immutable tag (`images.yml`, `publish.yml`).
- **Provenance and SBOM (since 2026-12-19).** Every image pushed by `images.yml` is signed by its
  `attest` job: a SLSA build provenance (`actions/attest-build-provenance`) and an SPDX SBOM
  (syft run as a container by `.github/scripts/image-sbom.sh`, + `actions/attest`; no third-party Action: the repository allows only GitHub's own and a short list), as GitHub attestations on the image **digest**. The same
  applies to the arm64 image and the `multiarch` index of `images-arm64.yml`. Why not BuildKit's
  `--provenance=mode=max --sbom=true`: it makes every image an index with `unknown/unknown` entries
  (the GHCR package page becomes unreadable, the reason for `--provenance=false`) and needs a second
  `--push` after the smoke test. Attesting the digest keeps the image a single manifest, adds nothing
  to the registry (`push-to-registry` stays off) and does not touch "build once, retag":
  `imagetools create` keeps the digest, so the attestation of the PR image is the one of `sha-<main>`
  and `dev`. Gate: before a retag on merge, `.github/scripts/image-attested.sh <digest>` must find both
  attestations (and the retagged tag must resolve to the same digest); otherwise the service is
  rebuilt, never promoted unsigned. The `attest` job also reads the attestation back by digest.
  Verify by hand: `gh attestation verify oci://ghcr.io/<repo>/<service>:sha-<7> -R <owner>/<repo>`.
  Callers of `images.yml` (`pr.yml`, `publish.yml`) must grant `id-token: write` and
  `attestations: write`. Tests: `tests/test_image_attestation.py`. Limits: the provenance is
  GitHub's (the workflow run), not BuildKit's build-step detail; fork PRs and merge trains publish
  nothing and so attest nothing.
- **Android.** `android-release.yml` (manual, `release` environment, reviewer approval) releases
  only the apps whose code changed, one GitHub Release per app, tag `<app>-vX.Y.N`, `channel`
  `dev` (pre-release, default) or `stable`; `android-promote.yml` moves a release between the two.
  Details: [android.md](android.md).
- **iOS.** `ios-testflight.yml` (manual or tag `ios-<app>-vX.Y.Z`, never `chat-v*`) calls
  `ios-testflight-build.yml` on `macos-15` with `secrets: inherit`; environments `testflight`
  (approval) and `testflight-build` (secrets). Details: [ios-build-ci.md](ios-build-ci.md).
  Without `upload=true` a run stops after `validate` and sends nothing to App Store Connect. The
  `testflight` environment only accepts `main` and `ios-*-v*` tags: a dispatch from any other branch
  stops at the approval job. GitHub sometimes never gives a macOS runner; the retries live inside the
  one run (up to five attempts, one approval), so do not re-run it by hand.
- **Install bundle.** `install-bundle.yml` builds the ~120 KB installer bundle that `get.sh` downloads
  (a check on every pull request that touches the installer: built twice, must be identical, unpacked
  WITHOUT the repository and run with `install.sh --dry-run`). A push to `main` that touches install
  files re-points the rolling pre-release `install-dev` (the **dev** channel). `install-promote.yml`
  (manual, `release` environment, reviewer approval) publishes the **stable** channel as `install-vX.Y.Z`
  with the images pinned to one tested set, checked anonymously on GHCR first. It is the only workflow
  that marks a release as the repository's *latest*, so `releases/latest/download/get.sh` is always the
  last stable install. Details: [../install/quickstart.md](../install/quickstart.md#install-without-git).
- **Desktop.** `desktop-release.yml` (manual or tag `desktop-v*`): the `build` job runs in the `release`
  environment, which holds the `APPLE_*` and `TAURI_SIGNING_*` secrets. Approval is per environment per
  run, so a single reviewer confirmation releases all eight matrix legs.
- **Rule:** only the apps actually updated get a release.

## What runs when (pull requests to `main`, `pr.yml`)

| | Every push (opened / synchronize / reopened) | With label `ci:full` (event `labeled`, and every later push while the label stays) or at `ready_for_review` |
|---|---|---|
| Light | `Gates` (secrets, licences, pins, commit hygiene, SPEC, migrations gate), `Lint`, `Privacy` and `migrations` on their own paths | same |
| Heavy | not run | `Tests` (Python, Go, eri-pi, settings smoke), `Build images`, `Android` (tests + debug APK, one job), `Install smoke` (own paths), `iOS compile (Linux)` (own paths) |

`Android parity shots` and the per-app `android-*-apk.yml` are manual
(`workflow_dispatch`) and unchanged.

## "Full CI" status and "Checks result"

- **Checks result** (job `gate`): in a light run it is green when the light
  checks are green; in a full run it also needs Tests, Images and Android to be
  `success` or `skipped` (nothing to do).
- **Full CI** (commit status written by the `gate` job on the PR head SHA):
  - `pending` "full CI not requested (label ci:full)" - light run on a PR that
    touches more than documentation;
  - `success` "not needed (documentation only)" - only `*.md`, `docs/`,
    `LICENSE`, GitHub templates changed;
  - `success` "full: ..." / `failure` - result of a full run.
- A commit status (not a failing check) is used on purpose: it stays
  `pending` without turning the run red, so no failure e-mail per push.
- **What GitHub enforces and what the merge tool enforces.** The `main`
  ruleset requires `Checks result` and `Privacy guard` only: the checks a PR
  from a fork can produce. `Full CI` is NOT in the ruleset (a fork PR cannot
  write it, see above), so the maintainer's merge routine (a private script, not in this repository) must enforce it: merge
  only when `Full CI` is `success` on the head SHA and no check failed.
  `Checks result` itself works for forks: it is derived from the jobs' results
  and a failed status write is only a warning. Add the label **before** waiting:
  `gh pr edit <N> --add-label ci:full`.
- Renovate/dependabot PRs behave like any other: add the label (docs-only PRs
  need nothing).
- Do not add or remove other labels while the full run is in progress: any
  label event restarts the run (the previous one is cancelled).

## Why main trusts only a full PR run

`checks.yml` and the Android promotion skip tests/builds on main when the PR
head already passed `pr.yml` on the same tree. A light run is green too, so the
promotion (`.github/scripts/build-una-volta.sh promozione`) now also requires
the head's `Full CI` status to be `success` and to start with `full` (the legacy `completo` prefix is still accepted).
Callers therefore need `statuses: read` (set in `publish.yml`, `android-apk.yml`).
Push to `main` keeps its path filters; images are promoted only when the PR
published them (full run), otherwise rebuilt.

## Concurrency

All PR workflows use `cancel-in-progress: true` (group per PR number). Release,
tag and main groups never cancel (`publish`, `android-apk`, `android-release`,
`desktop-release`; `privacy` on main/tags; `images-arm64` on tags). The manual
`android-{chat,notes,tasks,phone}-apk.yml` cancel only on non-main, non-tag refs.
No duplicated trigger was found: `privacy.yml` is `pull_request` + push to
main/tags (no branch push), `pr.yml` is the only PR entry for tests/images/
Android, and `android-apk.yml` runs only on main.

## Gradle cache

Already in place: `org.gradle.caching=true` in `apps/brain-android/gradle.properties`
and the init script `.github/gradle/ci-build-cache.init.gradle`, which points the
local build cache at `/gradle-build-cache` (shared by all runners, selected by
`_android-app.yml` when the directory is writable). What would still help on
the host (not done here): a read-only shared dependency cache
(`GRADLE_RO_DEP_CACHE` pointing to a shared dir) so each runner's own
`/root/.gradle` does not re-download dependencies; a shorter lock scope or a
second emulator lock slot (the lock serialises ALL Android builds, even those
that do not need the emulator).

## Reductions of 2026-11-30 (measured on the runs since 2026-11-28)

What the 70 latest `PR` runs and 21 latest main Android runs showed: about half
of the runner minutes of an Android job are spent **waiting for the host build
lock** (`/apk-drop/emulator.lock`), not building (PR: 147 of 289 min, median
wait 9 min, max 20; main: 70 of 162 min); Gradle itself takes 3-6 min. Main
rebuilt and re-tested Android on every merge because the APK promotion only
exists for a single-app merge and never applied in the sample (a core change
touches all apps).

- **Main, Android: "already verified on the PR".** On push to `main`, if the
  merged PR head has `Full CI` = `full`, a successful `pr.yml` run and
  every path under `apps/brain-android` (plus the shared CI files) is
  **identical** between head and main, the Gradle step builds only
  `assembleDebug` of the touched apps (the versionCode differs, so the APK must
  still be built) and skips tests, lint and the R8 release check, which ran on
  those very files in the PR. Any doubt (API error, PR behind main, light run)
  runs the full task set as before.
- **PR: Android job only when the PR can touch an app.** `Mode` computes
  `android` from the PR file list (superset of the app path filter); when false
  the job is skipped instead of occupying a runner for ~10 s (about 4 in 10
  Android jobs in the sample).
- **iOS compile (Linux)** now runs only with the `ci:full` label (or at
  `ready_for_review`), no longer on every push, and ignores changes limited to
  `androidMain` / `androidUnitTest` / `androidInstrumentedTest`.
- **Gradle daemon killed from outside: one visible retry.** `android-gradle.sh`
  re-runs the build once (with `--max-workers=2`, same lock, build cache warm)
  only when the log says "Gradle build daemon disappeared unexpectedly" and
  shows no failed test and no compile error. Everything else, a second daemon
  death included, fails as before. It is noted in the job summary.
- **Lock slots.** Repository variable `ANDROID_BUILD_SLOTS` (default 1 = the old
  single lock). With 2, two Android builds may run at once (second lock file
  `/apk-drop/build-slot-1.lock`); each extra slot is one more Gradle JVM in RAM,
  so check `free -g` on the host before raising it.


## Fail-fast (2026-11-30)

When a heavy job of a PR run (Tests, Settings smoke, eri-pi, Build images,
Android Gradle step) fails for a real reason, `.github/actions/fail-fast` writes
`Full CI` = **failure** ("fail-fast: <job> failed, rest of the run cancelled"),
adds a line to the job summary, and cancels **this run only** (`github.run_id`,
never another PR's). The cancelled jobs show as CANCELLED, which the maintainer's merge routine
already counts as failed (they read the LAST run of each check
and treat CANCELLED like FAILURE), and `Full CI` is explicit, not pending.

Not cancelled, so still retryable: a failed checkout / dependency install (the
step is gated on the setup step having succeeded), and any failure whose log
matches an infrastructure signature (Gradle daemon killed, Robolectric
`DirectoryNotEmptyException`, name resolution, connection reset/timeout, 5xx,
lost runner, full disk, registry rate limit). Only on `pull_request` events:
main and tags run to the end. The calling jobs of `pr.yml` got
`actions: write` + `statuses: write` for this (fork PRs have a read-only token:
the action then only warns).

## Measurements (last 300 runs, 2026-11-27 11:26 to 2026-11-28 17:55)

Before: 55 `PR` runs on 47 branches (1.17 runs per PR; max 3), median run 8.3 min
(max 24.9). Per job in those runs (median / max, minutes): Android Tests + APK
7.2 / 20.9 (38 runs), Python tests 3.6 / 5.9, Settings smoke 1.9, eri-pi 0.7, Go
0.6, Build images 0.6 / 1.3, Gates 0.2, Lint 0.2. Job start delay median 0, max 3.2
in this window (the multi-hour queues are not in the sample). Other workflows:
Android apps (main) 10.7 median, Publish 0.9, iOS compile 3.6, Privacy 0.2.

Expected after: every PR still pays the heavy set once, but a push, a rebase or a
red-gate fix no longer does: heavy runs per PR drop from 1.17 to 1.0, i.e.
about 15% of the heavy runner time in this window (about 8 of 55 runs, roughly
100 runner-minutes) and more where agents push 2-3 times. The saving is not
larger because most PRs in the window had a single push. Numbers after the change
must be re-measured from `gh run list` after a week.
