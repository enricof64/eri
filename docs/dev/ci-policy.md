# CI policy: light on every push, heavy once

Decision (2026-11-28): the self-hosted runners (eri-1..3 since 2026-11-30, one 28-thread
machine) and the host lock for Android builds (`flock /apk-drop/emulator.lock`)
turn every extra heavy run into queue time. So a push to a pull request runs
only the **light** checks; the **heavy** ones run **once**, on the branch that
is about to be merged.

## What runs when (pull requests to `main`, `pr.yml`)

| | Every push (opened / synchronize / reopened) | With label `ci:full` (event `labeled`, and every later push while the label stays) or at `ready_for_review` |
|---|---|---|
| Light | `Gates` (secrets, licences, pins, DCO, SPEC, migrations gate), `Lint`, `Privacy` and `migrations` on their own paths | same |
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
  - `success` "completo: ..." / `failure` - result of a full run.
- A commit status (not a failing check) is used on purpose: it stays
  `pending` without turning the run red, so no failure e-mail per push.
- **The repository is private on the free plan: branch protection is not
  available.** Nothing in GitHub enforces "Checks result" or "Full CI"; the
  merge tool (`merge2.sh`) must. Merge only when `Full CI` is `success` on the
  head SHA and no check failed. Add the label **before** waiting:
  `gh pr edit <N> --add-label ci:full`.
- Renovate/dependabot PRs behave like any other: add the label (docs-only PRs
  need nothing).
- Do not add or remove other labels while the full run is in progress: any
  label event restarts the run (the previous one is cancelled).

## Why main trusts only a full PR run

`checks.yml` and the Android promotion skip tests/builds on main when the PR
head already passed `pr.yml` on the same tree. A light run is green too, so the
promotion (`.github/scripts/build-una-volta.sh promozione`) now also requires
the head's `Full CI` status to be `success` and to start with `completo`.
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
  merged PR head has `Full CI` = `completo`, a successful `pr.yml` run and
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
