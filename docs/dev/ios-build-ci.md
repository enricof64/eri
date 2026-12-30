# iOS build check in CI (manual)

> Optional Linux pre-check (klib compile of all modules, no Mac, runs on PRs touching `core/**` or `app-ios-*`): `.github/workflows/ios-compile-linux.yml`, not part of "Checks result"; it does not verify link or tests.

Workflow: `.github/workflows/ios-build.yml`. **Manual only** (`workflow_dispatch`): macOS jobs are slow and scarce (and were billed at about ten times a Linux minute while the
repository was private), so nothing here runs on a pull request or a push.

## How to run it

```
gh workflow run ios-build.yml --ref <branch> -f app=all                  # chat | note | task | brain | all
gh workflow run ios-build.yml --ref <branch> -f app=task -f tests=true   # plus shared-core tests on the simulator
gh run list --workflow ios-build.yml --limit 3
gh run watch <id>        # on failure: gh run view <id> --log-failed ; the artifact ios-build-<app>-logs has the xcodebuild log
```

Run it on the branch of a change that touches `app-ios-*`, `core/*/src/iosMain`, `apps/brain-ios/**` or a shared `commonMain` used by iOS,
before asking for a merge.

## What it covers (per app, one macOS job, timeout 45 min)

1. **Kotlin/Native link** of the static framework for `iosSimulatorArm64` (`:app-ios-<app>:linkDebugFrameworkIosSimulatorArm64`).
   Linux can type-check iOS Kotlin (`compileKotlinIosSimulatorArm64`) but cannot link; this is the first time the link is checked in CI.
2. With `tests=true`: `iosSimulatorArm64Test` of `:core:chatui`, `:core:tasks`, `:core:notes`, `:core:brainshell`, `:core:today`, `:core:sync`
   (runs the Kotlin/Native tests in the simulator).
3. **Swift + Xcode**: the project is generated (`ruby apps/brain-ios/generate-xcodeproj.rb <App>`, `xcodeproj` 1.28.1) and built with
   `xcodebuild -sdk iphonesimulator CODE_SIGNING_ALLOWED=NO build`. This compiles every Swift file (App Intents included) and runs the
   "Compile Kotlin" phase exactly as on the Mac.

## What it does NOT cover

- Running anything: no UI test, no launch on the simulator, no microphone, Face ID, QR scan, OIDC, notifications. Compiling is not working.
- Signing, entitlements, a Release/`iosArm64` archive, the privacy manifest, App Store validation, TestFlight. All need the Apple Developer account.
- A physical iPhone.

## Cost

Measured on the first green run (ERI Task, cold `~/.konan`, Gradle cache from a failed run before it): **8.5 minutes** of macOS for one app.
At the 10x rate that is about 85 "Linux minutes" per app, so `app=all` (four parallel jobs, each compiling `core/*` again) is about 35 macOS minutes:
launch one app when you changed one app. `tests=true` adds the simulator unit tests (never run yet).

## Gotchas found while building it

- **Xcode 26 is required.** The `macos-15` image defaults to Xcode 16.4, where the app links with `Undefined symbols: _OBJC_CLASS_$_UIViewLayoutRegion`
  (Compose Multiplatform references an iOS 26 class). The job picks the newest `/Applications/Xcode_26*.app` of the image and fails with a list if there is none.
  A `macos-26` runner label stayed queued for 6 minutes and was not used.
- **Why the workflow cannot be started from a branch before it is on `main`.** GitHub only registers `workflow_dispatch` workflows from the default branch
  (`gh workflow run` answers 404 until then). To try a change to the workflow itself, push a throwaway branch with a temporary `push:` trigger for that branch.
- **The artifact quota of the repository was full** when the first run failed, so `Upload logs on failure` could not store `xcodebuild.log`; read the failure from
  `gh run view <id> --log` (the `xcodebuild (simulator, unsigned)` step prints the last 80 lines).
- The Android parity gap list says no Swift file ever compiled in CI; this workflow compiles `ERIChat/ChatShortcuts.swift` and `ERIBrain/AppShortcuts.swift` too
  (when that app is selected).

## TestFlight workflow: per-app, affected-only, with automatic retries

Workflow `ios-testflight.yml` (calls `ios-testflight-build.yml` on `macos-15` with `secrets: inherit`, one call per app). This is the normal release path; the Mac script of [testflight.md](testflight.md) is the fallback. Six apps: `chat`, `brain`, `note`, `task`, `files`, `finance`.

**Which apps.** Owner rule: never release every app every time. Dispatch input `apps` defaults to `auto`: only the apps whose code
changed since THEIR last iOS release, each at its own next version, chosen by the shared planner `.github/scripts/release-plan.py
--platform ios --apps-json .github/ios-apps.json --tag-scheme 'ios-{prefix}-v{version}'` (last tag `ios-<app>-vX.Y.Z`, files changed since that
commit, does one reach the app's `paths` or a global path). `all` or a comma list override `auto`; `version` forces one version for the
released apps (the planner refuses one that is not higher than the app's last iOS tag). `.github/scripts/ios-release-select.py` is the
adapter: it calls the planner and builds the matrix. When nothing changed (docs, server, recipes, CI only) the `plan` job says so and the
run ends green: no approval, no macOS job. An app with no iOS tag yet counts as a first release (so the very first `auto` run builds all six).

**The catalog** `.github/ios-apps.json` is generated by `.github/scripts/ios-catalog.py --write` (a test fails when it is stale). Per app:
its Swift host `apps/brain-ios/ERI<App>` (+ `ERIChat.xcodeproj` for chat) and icon `design/icons/options/png/B-orb-<app>-dark.png`, its framework
module `apps/brain-android/app-ios-<app>`, and every Gradle module that framework depends on, TRANSITIVELY, read from the `project(":core:x")`
lines of the `build.gradle.kts` files (what the Kotlin/Native link follows), plus the `inputs` the Android catalog declares for those modules.
Global paths (a change releases all six apps): `apps/brain-ios/{Shared,ShareExtension,NotificationService,Widgets,scripts,VERSION,generate-xcodeproj.rb}`
and the Gradle build logic/version catalog. Android-only modules, docs, server, specs and workflows match nothing.

**Version alignment with Android.** The iOS version of an app is `max(planner's next iOS version, highest Android per-app tag <app>-vX.Y.Z)`: an
app released on both platforms at the same moment carries the same number, and it is never lower than the planner's (App Store rule below).

**Release tags.** After a dispatch that uploaded, job `record` (`ios-tag-releases.py`) creates `ios-<app>-vX.Y.Z` on the built commit for each app
whose "Upload to TestFlight" step succeeded; those tags are what the next `auto` plan compares with. A validate-only run leaves no tag.

**Tags.** `ios-<app>-vX.Y.Z` (e.g. `ios-chat-v1.1.24`) builds that one app at that version AND uploads (the tag is the explicit request).
Not `chat-vX.Y.Z`: `android-release.yml` creates those per-app tags itself, and a hand-pushed one must never upload to TestFlight.
`ios-*` also never matches the Android trigger `v*`. Protect `ios-*-v*` in the tag ruleset ([`go-public-checklist.md`](go-public-checklist.md)).

**Upload rule.** Never unless asked: `upload=true` (dispatch, needs a version and `main`) or an `ios-<app>-v*` tag. Otherwise the run stops after `validate`.

### One version source

`apps/brain-ios/VERSION` (`X.Y.Z`) is the committed default. `generate-xcodeproj.rb` reads it (or `ERI_MARKETING_VERSION`) for the app AND all
its extensions; `testflight.sh` passes it to `xcodebuild` as `MARKETING_VERSION`. The committed `ERIChat.xcodeproj` must carry the same
number: `tests/test_ios_version.py` and the build's first step fail otherwise. A release run writes its version (tag, or the planner's
per-app one) into `VERSION` and the project for that run (`python3 .github/scripts/ios-version-check.py --set X.Y.Z`; use the same
command to bump the committed default). The build number stays "minutes since 2026-01-01 UTC".

App Store rule: for a given bundle id `CFBundleShortVersionString` may never go DOWN once a higher one was uploaded, and the build number must
rise within a version. The first iOS Chat build went out as `0.1.0`; moving to `1.1.x` is an increase, so it is accepted, and from now on iOS
follows the Android per-app version. Never lower it again (a per-app version below the last uploaded one is rejected by App Store Connect).

### Retries when GitHub gives no macOS runner

Sometimes GitHub never gives the macOS job a runner: after about 15 minutes the job is cancelled with the annotation "The job was not acquired
by Runner of type hosted even after multiple attempts", `runner_name` is empty and no step started. Nothing was built and nothing billed.
`gh run rerun --failed` is refused from inside the same run, and a re-run of a job that names the `testflight` environment asks the reviewer
again. So the retries are a chain INSIDE one run, with one approval for all the apps:

```
plan -> gate -> attempt1 -> decide-1 -> attempt2 -> decide-2 -> attempt3 -> decide-3 -> attempt4 -> decide-4 -> attempt5 -> decide-5
```

- `plan` (ubuntu, no environment): the apps and versions (see above). Nothing to release: the run ends here, green.
- `gate` (ubuntu, environment `testflight`, required reviewer, no secrets): the single click.
- `attemptN` (macOS, environment `testflight-build`, the secrets, no reviewer): a MATRIX of `{app, version}`, one build per app (`attemptN (chat)`, ...).
- `decide-N` (ubuntu): runs only if `attemptN` failed or was cancelled and nobody cancelled the run. Per app it reads the jobs with `GITHUB_TOKEN`
  (`.github/scripts/ios-retry-decide.py`), writes the verdict in its summary, and when some apps got no runner waits 120 s; `attempt(N+1)` then builds
  ONLY those apps. An app that succeeded (maybe uploaded) is never built twice; an app that really failed is final.

How an app's attempt is classified (the first matching row wins; only "not acquired" retries):

| What the API shows for the app's macOS job | Category | Action |
| --- | --- | --- |
| conclusion success | `succeeded` | nothing |
| any step with a conclusion other than skipped/null | `step_failed` (build, signing, check, validate, upload) | not retried |
| `runner_name` set, no step | `runner_assigned` | not retried |
| no runner, no step, annotation "not acquired by Runner" | `not_acquired` | retry (attempts 1-4); on attempt 5 the run FAILS: "also got no macOS runner: giving up" |
| no runner, no step, other or unreadable annotation (environment rule, billing, permission) | `no_runner_other` | not retried |
| the run itself was cancelled by a person | decide is skipped | nothing |

The **run badge can stay red (or cancelled) even when a later attempt passed**: the truth is the last `attemptN (app)` and the decide summaries.
The ipa/log artifact is named `eri-<app>-testflight-<run id>`.

Set-up (owner, once): environments `testflight` (reviewer, no secrets) and `testflight-build` (the secrets, no reviewer), both restricted to
`main` and tags `ios-*-v*`; the per-app secret names are in [`go-public-checklist.md`](go-public-checklist.md). An app whose profiles are not there yet
fails in the first step of its macOS job (before the slow setup) with the list of its missing secret names (the `plan` job has no environment, so it cannot read secrets: it prints the names each selected app needs in its summary); the other apps are unaffected. The workflow never runs on a pull request.

Not testable without a real outage or a real Mac: the decide logic is unit-tested on API-shaped fixtures (`tests/test_ios_retry_decide.py`), including
the matrix cases; the job names `attemptN (<app>) / ...` of a matrix over a reusable workflow, the planner's real output and the first real "not acquired"
event are confirmed by the first runs (if decide cannot find an app in a job name it does NOT retry: the safe direction).
