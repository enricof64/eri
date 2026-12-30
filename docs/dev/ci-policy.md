# CI policy: full CI on every non-draft pull request

## Current policy (2026-12-19): the full CI is mandatory for every ready PR

- **One feature = one pull request**, even with many commits. Pull requests are
  merged **one at a time**; no batching.
- **Draft = light only.** A draft PR runs the light gates (secrets, licences,
  pins, lint, plan, plus `Privacy` and `migrations` on their own paths) and
  nothing heavy. Work in progress belongs in a draft.
- **Non-draft = full CI, on every push.** A PR opened ready, or a draft marked
  ready (`gh pr ready <N>`, event `ready_for_review`), runs `Tests`, `Build
  images`, `Android` (touched apps) and the path-scoped heavy workflows
  (`Install smoke`, `iOS compile (Linux)`). A new push cancels the previous run
  of the same PR (see Concurrency), so only the latest head pays.
- **`Checks result` is the full CI.** It is red unless the gates AND tests,
  images and Android are `success` or `skipped`. Required in branch protection
  (see below), it is what makes the full CI mandatory for the merge.
- **The label `ci:full` is a no-op.** It is still recognised so older merge
  scripts (add the label, wait for `Full CI` = success) keep working, but it
  triggers nothing: label events are not in the `pr.yml` trigger list, so adding
  it never cancels or restarts a run, and a draft with the label stays light.
- **Documentation-only PRs** (the same filter as before: `*.md` outside runtime
  prompts/skills, `docs/`, `LICENSE`, GitHub templates) have nothing heavy to run:
  no image build, no Android. `Checks result` is green with the light gates and
  `Full CI` is success "not needed (documentation only)".
- **No CI without a PR.** No workflow listens to pushes of arbitrary branches:
  `push` triggers exist only for `main` and tags (a test checks it).
- **Pull requests from forks** run the same set on GitHub-hosted runners with a
  read-only token and no secrets, after GitHub's approval for outside
  collaborators (that approval is the maintainer's review). The token is
  read-only, so the `Full CI` status cannot be written there, but `Checks
  result` is derived from the jobs' results and works.
- Heavy jobs cost real minutes. The repository is public: the runner variables
  (`CI_RUNNER*`) are gone and the jobs run on GitHub-hosted runners, in
  parallel. (Measurements below were taken on the earlier single self-hosted
  runner and the host build lock; they are history.)
- Before every push: `scripts/precheck.sh` (next section).

### Branch protection: checks to mark as required (owner, in the repo settings)

On `main`, require exactly these status checks (the names the workflows write):

- `Checks result` (job `gate` of `pr.yml`): the whole full CI in one check;
- `Privacy guard` (`privacy.yml`).

Do NOT require `Full CI` (a commit status that a fork PR cannot write), nor the
path-scoped workflows (`Install smoke`, `Mail JMAP (real Stalwart)`, `iOS compile (Linux)`, `migrations`,
`providers`, `dependency-audit`): with path filters they are simply absent when
the PR does not touch their paths, and a missing required check blocks the merge
forever. Optionally also require "branches up to date" and keep "Do not allow
bypassing". `scripts/public-launch.sh` already lists the first two.
Known limit: the path-scoped heavy workflows are not part of `Checks result`;
a maintainer reads them in the PR checks list. Folding them in (calling them from
`pr.yml` with a path flag from `modo`) is a possible follow-up.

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

| | Draft PR (every push) | Non-draft PR (every push, and at `ready_for_review`) |
|---|---|---|
| Light | `Gates` (secrets, licences, pins, commit hygiene, SPEC, migrations gate), `Lint`, `Privacy` and `migrations` on their own paths | same |
| Heavy | not run | `Tests` (Python, Go, eri-pi, settings smoke), `Build images`, `Android` (tests + debug APK, one job), `Install smoke` (own paths), `iOS compile (Linux)` (own paths) |

Docs-only PRs skip the heavy row in both columns. `Android parity shots` and the
per-app `android-*-apk.yml` are manual (`workflow_dispatch`) and unchanged.

## "Full CI" status and "Checks result"

- **Checks result** (job `gate`): green only when the gates are green and, for a
  non-draft PR with something to build, Tests, Images and Android are `success`
  or `skipped` (nothing to do). Red if any is `failure` or `cancelled`, if the
  `modo` job failed, or if a non-draft PR somehow got no full run. For a draft
  it is green with the light gates (a draft cannot be merged; marking it ready
  starts a new run that replaces it).
- **Full CI** (commit status written by the `gate` job on the PR head SHA):
  - `pending` "draft: full CI runs when marked ready for review" - draft PR;
  - `success` "not needed (documentation only)" - only `*.md`, `docs/`,
    `LICENSE`, GitHub templates changed;
  - `success` "full: ..." / `failure` - result of a full run.
- A commit status is kept next to the check because merge scripts and the
  promotion on main read it: `Full CI` = `success` with a description starting
  with `full` (the legacy `completo` prefix is still accepted).
- **What GitHub enforces.** The `main` ruleset requires `Checks result` and
  `Privacy guard` (see "Branch protection" above). Since `Checks result` now
  embodies the full CI, GitHub itself enforces it; `Full CI` stays out of the
  ruleset (a fork PR cannot write it), and the maintainer's merge routine
  (a private script, not in this repository) may keep checking it as before.
- **Existing merge queues keep working.** A script that adds `ci:full` and waits
  for `Full CI` = success needs no change: the label does nothing, the full run
  is already in progress (or finished) for the head, and the status turns
  `success` when it is green. The one thing to avoid is running that script on a
  draft: the status stays `pending` until the PR is marked ready.
- Renovate/dependabot PRs behave like any other non-draft PR; docs-only PRs
  need nothing.
- Label events no longer restart a run. A new push or `ready_for_review` does.

## Why main trusts only a full PR run

`checks.yml` and the Android promotion skip tests/builds on main when the PR
head already passed `pr.yml` on the same tree. A light run is green too, so the
promotion (`.github/scripts/build-una-volta.sh promozione`) now also requires
the head's `Full CI` status to be `success` and to start with `full` (the legacy `completo` prefix is still accepted).
Callers therefore need `statuses: read` (set in `publish.yml`, `android-apk.yml`).
Push to `main` keeps its path filters; images are promoted only when the PR
published them (full run), otherwise rebuilt.

## Concurrency

**Publish (main, tags) is one concurrency group per commit** (`publish-<ref>-<sha>`, `cancel-in-progress: false`). With a group per ref GitHub keeps only one *pending* run and cancels the older pending one when a newer push arrives: 54 of the last 100 main Publish runs ended `cancelled` that way and their commits got no `sha-<main>` image tag. Also, an unrelated red job (tests, lint) no longer skips the images of a main push (tags still need green gates and tests). Every main push re-tags the unchanged services to `sha-<main>` (`scripts/image-for-commit.sh --retag`); see docs/operate/upgrade.md.

All PR workflows use `cancel-in-progress: true` (group per PR number), which is
what keeps the full-on-every-push policy cheap: a push, a rebase or
`ready_for_review` cancels the run still in progress for the previous head. Release,
tag and main groups never cancel (`publish`, `android-apk`, `android-release`,
`desktop-release`; `privacy` on main/tags; `images-arm64` on tags). The manual
`android-{chat,notes,tasks,phone}-apk.yml` cancel only on non-main, non-tag refs.
No duplicated trigger was found: `privacy.yml` is `pull_request` + push to
main/tags (no branch push), `pr.yml` is the only PR entry for tests/images/
Android, and `android-apk.yml` runs only on main.

## Stacked PRs: after the base merges, rebase and push

A stacked PR (base = another PR's branch) loses its base when that branch is
deleted at merge. GitHub then retargets the PR to `main` but the head does not
move, so by itself no `synchronize` event fires and **no CI runs**. Runs that
were cancelled in the meantime are never resumed either.

**Rule: when the base of a stacked PR has merged, rebase the PR onto `main`
and push** (`git rebase --onto origin/main <old-base> <branch>`, then a normal
force-with-lease push; never `gh pr update-branch`). That is the reliable path.

Safety net: `pr.yml` also listens to `edited`, but acts only when the event
carries `changes.base` (a retarget). Title and body edits get a throwaway
concurrency group and every job is skipped, so they cannot cancel a full run.
`reopened` and `ready_for_review` were already triggers. Limits: the `edited`
event may not arrive when the merge or the branch deletion is done with a bot
token, and after a squash merge the merge ref of the retargeted PR can conflict
and the checkout fail: in both cases rebase and push. The path-scoped workflows
outside "Checks result" (`install-smoke`, `mail-jmap-real`, `ios-compile-linux`, `privacy`,
`migrations`) are not retriggered by a retarget; a push does it.

## When Android runs on a PR (skip rules)

`pr.yml` job `Mode` decides before anything is queued:

| PR touches | `Build images` / `Tests` | `Android` |
| --- | --- | --- |
| documentation only (`*.md`, `docs/`, LICENSE, templates) | skipped | skipped |
| Python / Rust / Go / other, nothing below | by their own path filters | **skipped** |
| `apps/brain-android/**`, `.github/android-apps.json`, `.github/gradle/**`, `.github/actions/build-una-volta/**`, `.github/scripts/build-una-volta.sh`, `.github/workflows/_android-app.yml` and `android-*apk.yml`, `shared/board-golden/**`, `integrations/portfolio-tracker/contract/finance-read-v1/**` | by path | runs (and `_android-app.yml` then picks only the touched apps) |

The last two paths are inputs that the Android core modules read (see `inputs` in
`android-apps.json`); `tests/test_ci_android_skip.py` fails if the filter in `pr.yml`
stops covering a path of the catalog, so the skip can never hide a build.

A skipped job is not a failed one: `Checks result` accepts `success` and `skipped`
for Tests, Images and Android, and is red only for `failure`/`cancelled` of a job
that was supposed to run. Main (`publish.yml`, `android-apk.yml`) is unaffected: it
keeps its own filters and the "already verified on the PR" shortcut.

Reading a red run: the summary of `Checks result` starts with **First real failure**
(earliest failed job, its step, the error line and whether it looks like
infrastructure). Jobs listed as "cancelled by fail-fast" stopped on purpose and are
not broken. Concurrency groups are per workflow and per PR, so a run is only ever
cancelled by a newer push to the same PR, never by another workflow.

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
- **iOS compile (Linux)** (since 2026-12-19 it runs on every non-draft PR touching its paths; between 2026-11-30 and then it needed the `ci:full` label) ignores changes limited to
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

(History of the 2026-11-28 "heavy once" policy, replaced on 2026-12-19; re-measure from `gh run list` after a week of the new one.) Expected after: every PR still pays the heavy set once, but a push, a rebase or a
red-gate fix no longer does: heavy runs per PR drop from 1.17 to 1.0, i.e.
about 15% of the heavy runner time in this window (about 8 of 55 runs, roughly
100 runner-minutes) and more where agents push 2-3 times. The saving is not
larger because most PRs in the window had a single push. Numbers after the change
must be re-measured from `gh run list` after a week.

## Fewer failure emails (added 2026-12-19)

Measured on the 24 hours before this change (269 runs): the emails came from
**real failures**, not from cancelled runs. A run cancelled by a newer push ends as
`cancelled`, and GitHub does not mail those. The failed runs were: lint and gate
steps that were really red (word-guard, ruff, spdx-headers, env sources), Android
tests, and Install smoke. Every red PR run shows two red jobs (the failing job and
"Checks result") but that is ONE run, so one email.

What the repository does to keep the noise to real failures:

- "Checks result" uses `if: ${{ !cancelled() }}` (not `always()`): it still turns red
  when a dependency fails, but it does not start or end red inside a run that was
  cancelled.
- `.github/scripts/retry-net.sh` re-runs a command ONCE only when its output shows a
  transient network or registry error (used for `pip install`, `npm ci`, the gitleaks
  download). Any other failure is returned at once.
- `.github/scripts/android-gradle.sh` re-runs ONCE when every failed test is in
  `FLAKY_CLASSES` (timing tests: `KeypadSpeedTest`, `WikiControllerTest`). If the
  retry fails too the job is red. Keep that list short and fix the test instead.
- No `continue-on-error` on gates or tests: a red gate must stay red. It is used only
  for best-effort steps (artifact cache download, optional runner tasks).
- A checkout that cannot reach github.com is not retried by the repository
  (`actions/checkout` has no retry input); re-run the failed job.

### Reducing the emails on the account (GitHub side)

Per the GitHub documentation ("Managing GitHub Actions notifications"):
Settings -> Notifications -> System -> Actions. You can choose where to be notified
(Email, On GitHub) and tick **Only notify for failed workflows**. The notification
settings page is also where you switch Email off for Actions and keep only the
web inbox. The pages I read do not document other filters (for example "only runs
I triggered"), so do not rely on one.

The agents push with the owner's token, so the runs they start belong to the owner
and the failure emails go to that account. To receive fewer of them without losing
real failures: set Actions to failed-only, and use a bot or machine account (or a
GitHub App) for agent pushes so their runs are not attributed to the owner. The
notification routing for a different account is GitHub's behaviour; verify it on
the first red run.

### Known causes of real failures seen in the window (not masked)

Install smoke failed on four different branches in the same way ("service
eri-mcp is not running" after the hardening-that-fails-on-purpose step). It is
consistent, not a flake, so it is deliberately not retried or made non-blocking:
it needs its own fix.
