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
