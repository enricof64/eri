# iOS build check in CI (manual)

> Optional Linux pre-check (klib compile of all modules, no Mac, runs on PRs touching `core/**` or `app-ios-*`): `.github/workflows/ios-compile-linux.yml`, not part of "Checks result"; it does not verify link or tests.

Workflow: `.github/workflows/ios-build.yml`. **Manual only** (`workflow_dispatch`): the repository is private and GitHub's hosted macOS runners
cost about ten times a Linux minute, so nothing here runs on a pull request or a push.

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

## TestFlight workflow: automatic retries when GitHub gives no macOS runner

Workflow `ios-testflight-chat.yml` (calls `ios-testflight-chat-build.yml`). Sometimes GitHub never gives the macOS job a runner: after
about 15 minutes the job is cancelled with the annotation "The job was not acquired by Runner of type hosted even after multiple
attempts", `runner_name` is empty and no step started. Nothing was built and nothing billed. `gh run rerun --failed` is refused from
inside the same run, and a re-run of a job that names the `testflight` environment asks the reviewer for approval again. So the
retries are a chain INSIDE one run, with one approval:

```
gate -> attempt1 -> decide-1 -> attempt2 -> decide-2 -> attempt3 -> decide-3 -> attempt4 -> decide-4 -> attempt5 -> decide-5
```

- `gate` (ubuntu, environment `testflight`, required reviewer, no secrets): the single click.
- `attemptN` (macOS, environment `testflight-build`, the 10 Apple secrets, no reviewer): the whole build, as before.
- `decide-N` (ubuntu): runs only if `attemptN` failed or was cancelled and nobody cancelled the run. It reads the jobs of the run with
  `GITHUB_TOKEN` (`actions: read`, `checks: read`) through `.github/scripts/ios-retry-decide.py`, writes the verdict in its summary,
  and on a retry waits 120 s, then `attempt(N+1)` starts. Concurrency stays `testflight-chat`, no cancel-in-progress.

How an attempt is classified (the first matching row wins; only the row "not acquired" retries):

| What the API shows for the attempt's macOS job | Category | Action |
| --- | --- | --- |
| conclusion success | `succeeded` | nothing (decide is skipped) |
| any step with a conclusion other than skipped/null | `step_failed` (build, signing, check, validate, upload) | not retried |
| `runner_name` set, no step | `runner_assigned` | not retried |
| no runner, no step, annotation "not acquired by Runner" | `not_acquired` | retry (attempts 1-4); on attempt 5 the run FAILS: "also got no macOS runner: giving up" |
| no runner, no step, other or unreadable annotation (environment rule, billing, permission) | `no_runner_other` | not retried |
| the run itself was cancelled by a person | decide is skipped | nothing |

How to read it: open the run, each `decide-N` summary says "Attempt N: no macOS runner, retrying", "not retried: <reason>", or
"FAILED after 5 attempts". The **run badge can stay red (or cancelled) even when a later attempt passed**, because the failed or
cancelled attempt job remains in the run: the truth is the last `attemptN` and the decide summaries. The ipa/log artifact is named
`eri-chat-testflight-<run id>`; every attempt uploads one with the same name only if it ran steps (a not-acquired attempt has none).

Set-up (owner, once): environment `testflight` (reviewer, no secrets) and `testflight-build` (the 10 secrets, no reviewer), both
restricted to `main` and tags `chat-v*` ([`go-public-checklist.md`](go-public-checklist.md)). The workflow still never runs on a pull
request, and `upload` still needs an explicit version and `main` or a `chat-v*` tag. A tag push `chat-vX.Y.Z` is the explicit request
and goes through the same gate approval.

Not testable without a real outage: the decide logic is unit-tested on API-shaped fixtures (`tests/test_ios_retry_decide.py`); the
first real "not acquired" event confirms that `cancelled()` stays false for it (if it did not, decide would be skipped and nothing
would be retried: the safe direction).
