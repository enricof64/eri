# CI policy: light on every push, heavy once

Decision (2026-11-28): the self-hosted runners (eri-1..3 since 2026-11-30, one 28-thread
machine) and the host lock for Android builds (`flock /apk-drop/emulator.lock`)
turn every extra heavy run into queue time. So a push to a pull request runs
only the **light** checks; the **heavy** ones run **once**, on the branch that
is about to be merged.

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
SPEC sections, prompt-language, runner-guard, pin-check, licence-check, migrations
gate, i18n-lint / roundtrip / check, ui-lint, ruff, a port of the Android
`NoHardCodedStringsTest` ratchet (no Gradle needed), privacy-guard (the engine and
config as on the base, like CI; without gitleaks the secrets scan is left to CI),
the dashboard node tests (with `TZ=UTC`, like the runners), touched pytest files and
the `test_<module>.py` of touched sources, `eri-pi` tsc when `node_modules` exists.
Not covered: Gradle tests, images, whole suites (use `--all`), gitleaks without the
binary. It does not replace CI and changes no workflow. Tests: `tests/test_precheck.py`.

## The merge train: the heavy set once for a batch (since 2026-11-30)

`ci:full` on every PR still means one heavy run per PR. The normal way to merge
is now a **merge train** (SPEC §774): when 1..N PRs (default 6) are ready, one
script merges them into a temporary branch `train/<id>` made from `origin/main`
(one squash commit per PR, in order), runs **one** full CI on that merged tree
(`merge-train.yml`) and, if it is green, squash-merges every PR in the same
order. Nothing reaches `main` without a green full CI on the tree that becomes
`main` (the script checks that `main` did not move and that each merge produced
exactly the tested tree). Every PR only runs the light checks, as before.

```
scripts/merge-train.py plan            # what is ready, why the others are not, the proposed batch (changes nothing)
scripts/merge-train.py run [PR...]     # build the train, wait for ONE full CI, merge or bisect
scripts/merge-train.py status          # lock + train branches and their runs
```

Rules the script applies (no flags needed):

- A PR joins only if it is open, not draft, from this repository (**never a
  fork**), without the label `ci:full` or `no-train`, and its light checks are
  finished and green. `--exclude 12,13` leaves PRs out, `run 12 13` limits the
  train to those.
- A PR that touches `.github/workflows`, `.github/actions` or `.github/scripts`
  travels alone (it changes what verifies the others).
- A PR that conflicts leaves the train with a comment that names with whom
  (`main`, or an earlier PR of the train and the files). The branch is never
  updated for you: no `update-branch`, no label changes.
- Red train: the run is not repeated. The chain is bisected on prefixes (main +
  PR 1..k, one CI at a time); the first red prefix names the guilty PR, which
  gets `Full CI` = failure and a comment with the failed job and the run URL;
  the green PRs before it are merged (that prefix was tested), the rest goes in
  a new train. A cancelled, timed-out or never-started run is infrastructure:
  exit 2, nothing blamed, nothing merged.
- `main` moved (someone merged by hand) or a PR got a new push during the CI:
  nothing is merged, the train is rebuilt (twice at most). **Do not merge by
  hand while a train runs** (`status` shows it): the lock is only a convention
  for people.
- `Full CI` of each PR is written by the script right before it merges that PR:
  `completo: treno <id> ...` when no later PR of the train touches the same
  files, `treno: ...` otherwise (so the main-side shortcuts below only trust
  heads that were tested file-for-file). The old merge script, which reads
  `Full CI` = success on the head, keeps working; but it **adds the label
  `ci:full`** to every non-docs PR, which defeats the train: use `merge-train.py`
  instead, or remove that step.
- Exit codes: 0 done (also when a PR was dropped), 1 refused/usage, 2 CI
  infrastructure, 3 `main` changed while merging (the message lists what is
  merged and what is not; look at `main`'s own CI).

What the train runs: the gates and lint, `Tests`, `Build images` (build and
smoke test, **not pushed**), `Android` (apps touched by the whole batch) and,
on their paths, iOS compile, install smoke and migrations: the full set, once.
A batch of documentation only costs the gates (~2 minutes); a batch of scripts
only runs lint and tests, because images and Android have their path filters.

**When to still use the label `ci:full`:** one urgent PR that must not wait for
the others, or a fork PR you reviewed (the train never takes forks). It runs
`pr.yml`'s heavy set as described below, and you merge that PR by hand once
`Full CI` is `success`; no train is needed. Everything else: no label, let it
ride the next train.

Savings (estimate, to re-measure from `gh run list` after a week): a green train
of N PRs costs one heavy run instead of N; with 3 PRs per train that is about a
third of the heavy runner time, with 6 about a sixth. A red train costs
1 + ceil(log2 N) runs. Main still re-runs its own push workflows once per merged
PR (the images are rebuilt there: the train does not publish `sha-<head>` tags),
so the saving is on the PR side only.

First use: `merge-train.yml` exists on `main` only after the PR that adds it is
merged, so the first train starts with one small PR to see the real run.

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

## Standard way to merge: the train (2026-11-30)

`scripts/merge-train.py run` (no arguments) is the normal path: it takes every
ready PR (oldest first, up to 6), builds ONE merged tree, runs ONE full CI on it
and merges the PRs only if that is green (SPEC 774). Nothing reaches main
without a green full CI on the tree that becomes main, so normal PRs must NOT
get the `ci:full` label: with it each PR pays its own 20-30 min full run on top.
`ci:full` is for a single urgent PR merged by hand, or a fork PR after review.
Since this change a PR that already has `ci:full` is no longer excluded from the
train (it joins once its checks are finished and not red); `no-train` still
opts a PR out. `merge3.sh`/agents should stop adding the label and call
`merge-train.py run` instead.

## Fail-fast (2026-11-30)

When a heavy job of a PR run (Tests, Settings smoke, eri-pi, Build images,
Android Gradle step) fails for a real reason, `.github/actions/fail-fast` writes
`Full CI` = **failure** ("fail-fast: <job> failed, rest of the run cancelled"),
adds a line to the job summary, and cancels **this run only** (`github.run_id`,
never another PR's). The cancelled jobs show as CANCELLED, which `merge3.sh` and
`merge-train.py` already count as failed (they read the LAST run of each check
and treat CANCELLED like FAILURE), and `Full CI` is explicit, not pending.

Not cancelled, so still retryable: a failed checkout / dependency install (the
step is gated on the setup step having succeeded), and any failure whose log
matches an infrastructure signature (Gradle daemon killed, Robolectric
`DirectoryNotEmptyException`, name resolution, connection reset/timeout, 5xx,
lost runner, full disk, registry rate limit). Only on `pull_request` events:
main, tags and the merge train run to the end. The calling jobs of `pr.yml` got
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
