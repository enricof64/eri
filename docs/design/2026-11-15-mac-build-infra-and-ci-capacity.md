# Mac build infrastructure and CI capacity - design

Status: proposal (research only; no workflow, runner, secret or running service was changed or registered). Date: 2026-11-15.
Scope: (1) how busy the Linux CI really is and what to fix, (2) a self-hosted macOS runner and what a public repository does to
that idea, (3) signing and release pipelines once the paid Apple account exists, (4) the Mac Studio plan, (5) phases and checklists.

## 0. Summary

- **The Linux CI is not saturated, it is bursty.** Over the measured window (Section 1.1) the two runners were both busy for 4.2 h,
  one busy for 2.2 h and idle for 26 h. Median queue wait of a job is 26 s, p90 253 s, max 714 s. No job in the window waited an hour.
  What hurts is a burst of about 30 merges in one day, each firing 5 Android workflows + Publish + Privacy. The "queued over an
  hour" the owner sees is real but is a different thing: **6 runs (Privacy and PR of two branches) have sat in `queued` since
  2026-11-11 with no job at all** (a zombie left by the earlier outage); and the run-level wait of the never-cancelled
  `main` workflows reaches 6-10 minutes. Cancel the six zombies now (they also hide the real queue length).
- **Top three fixes, by gain/effort:** (a) stop the duplicate runs (Privacy fires on both `push` and `pull_request`; the
  desktop release fires on a tag push *and* a manual dispatch) and cancel the six zombie runs - hours of runner time for 1 h of work;
  (b) fold the five 10-second `Code/*` gate jobs into one job, because each one waits about 35 s for a slot to run for 10 s;
  (c) make the "build once, promote on merge" path of the five main-push Android workflows actually promote (today every one
  rebuilds for 2-4 minutes behind one shared lock), then add a third runner.
- **The desktop `.dmg` failure is probably not a missing Mac.** The hosted job dies in under a second with `The configuration
  'macos-14-arm64-us-xl' is not supported`, and GitHub's runner-images page says the macOS 14 image retires on 2026-11-02. The
  probable do-now fix is a label change (`macos-15` / `macos-26`), to be confirmed by the first run on the new label.
- **Verdict on a self-hosted Mac runner:** not on the owner's MacBook once the repository is public; on a public repository the
  *only* acceptable self-hosted macOS runner is a dedicated, ephemeral, non-personal machine that takes only trusted events
  (tag, push to `main`, manual dispatch). Until the repository flips, the MacBook can serve manual dispatches under a separate
  macOS user; after the flip, PR checks move to free GitHub-hosted runners, and the Mac Studio (if bought) does releases only.
- **Public flip is also the biggest capacity fix:** standard GitHub-hosted runners are free for public repositories, so PR CI can
  leave the home server entirely.
- **Paid Apple account checklist** is in Section 3.6; **Mac Studio recommendation** (M4 Max class, 64 GB, 1 TB, optional) in Section 4.

## 1. CI capacity on the Linux side

### 1.1 What was measured (read-only)

Source: `gh api` runs and jobs of this repository, plus the server's Prometheus (7-day aggregates).
**The window is not a full week**: the 7-day query returned 315 runs, 294 of them from 2026-11-15, 15 from 11-14 and 6 from
11-11 (the API holds no other run in 11-08..11-13). Treat the numbers as "one heavy day". 992 jobs
started (of which 72 were cancelled mid-run); 361 jobs in total never ran to completion (never started, cancelled or skipped). Self-hosted job time: 10.6 h, 9.9 h of it on 2026-11-15.

Runners today: two repository-scoped self-hosted runners (`eri-1`, `eri-2`, labels `eri,linux,x64`), each a container limited to
8 CPUs and 10 GB RAM, both persistent (not ephemeral). Every job reads `runs-on` from `vars.CI_RUNNER` (`["self-hosted","eri"]`).
Two other runner containers serve other repositories and are not counted.

| Quantity | Value |
|---|---|
| Jobs run on `eri-1` / `eri-2` | 453 / 471 (balanced) |
| Time with both runners busy / one busy / none | 4.2 h / 2.2 h / 26.3 h |
| Queue wait (created to started), all jobs | median 26 s, p90 253 s, max 714 s |
| Jobs that waited more than 2 min / 5 min | 184 of 924 (20 %) / 70 (8 %) |
| Jobs that waited more than 1 h | 0 started jobs; cancelled-while-queued jobs waited at most 375 s (72 jobs, median 15 s) |
| Queued / in-progress runs right now | 22 / 2 (a burst in progress when measured) |
| Host, 7-day Prometheus | CPU peak 85 %, mean 11 %; minimum available RAM 14 GB (of 94); load5 peak 40 on 28 threads |

Job-level wait never exceeds 12 min. Two things hide the "hour": (1) **run-level wait** (run created to first job started), which
adds the concurrency-group hold of the never-cancelled `main` workflows: median/p90/max in seconds are Publish 16/185/572, Android
Telefono 106/386/580, Android Task 2/423/529, Chat 186/312/461, Brain 196/249/356, Note 120/359/380, release 103/167/386, PR 15/109/307;
(2) **six jobless runs queued since 2026-11-11** (4 days) that no runner will ever take. At the moment of measurement 22 runs
were queued, the rest of them minutes old. Android jobs also wait *inside* the job on the shared lock, which no queue column sees.

Job durations (median / p90, seconds) and queue wait (median / p90), per job:

| Job | n | Duration | Queue wait | Hours |
|---|---|---|---|---|
| Tests (Python 3.14) | 35 | 221 / 272 | 29 / 162 | 2.2 |
| Android (PR, all touched apps) | 38 | 26 / 390 | 26 / 115 | 1.3 |
| Windows .msi (hosted) | 9 | 495 / 539 | 2 / 4 | 1.1 |
| Publish images | 6 | 540 / 587 | 2 / 27 | 0.9 |
| Code / Licences | 86 | 26 / 36 | 36 / 287 | 0.7 |
| ERI Chat, Brain, Telefono, Note, Task (push to main, one workflow each) | 12/9/9/9/9 | 232/199/193/171/113 median | 186/195/106/120/2 median | 2.3 together |
| Signed APKs to GitHub Release | 6 | 305 / 533 | 102 / 386 | 0.6 |
| Code / Secrets, What to check, SPEC numbers, Pinned versions | 86 each | 8-12 / 13-22 | 34-43 / 279-364 | 1.4 together |
| Privacy guard | 149 | 9 / 16 | 8 / 178 | 0.4 |
| Build images (PR) | 20 | 58 / 125 | 82 / 309 | 0.4 |

Long poles: Python tests (3.7 min, runs on every code PR), the five per-app Android push workflows (each rebuilds an app the PR
already built), image publish (9 min), and the Windows hosted job (8 min, not on the home server).

### 1.2 Why heavy jobs queue

1. **Only two slots, and small jobs take them.** A merge to `main` starts: Privacy, Publish, up to five Android push workflows and
   (on tags) the release. Each of the five `Code/*` gates is a separate job of about 10 s that waits a median 35 s for a slot
   (86 runs each). They use more waiting than working time and push the heavy jobs back.
2. **Android is serialised across runners.** `_android-app.yml` wraps Gradle in `flock /apk-drop/emulator.lock` on self-hosted,
   so *every* Android build on *every* runner queues behind one lock (deliberate: two Gradle daemons on one machine are heavy and the
   emulator is shared). A third runner would not shorten Android; it only relocates the waiting into the job. The five push
   workflows each rebuild one app (113-232 s) even though the PR already produced the same tree.
3. **Duplicate runs.** `privacy.yml` is `on: pull_request` + `on: push` with no branch filter, and its concurrency keys differ
   (`pr-number` vs `ref`), so neither cancels the other: 90 push + 48 PR runs of the same commits, 149 jobs. 92 of 198 push runs
   are on non-`main` branches. `desktop-release.yml` ran as `push` (tag) *and* `workflow_dispatch` for the same tag several times
   (all 9 recent runs show the macOS job cancelled in 1 s; the Windows half succeeded).
4. **Concurrency groups are right where they exist.** `pr.yml` cancels superseded runs per PR (12 cancelled), `install-smoke`
   too. `publish.yml` and the Android push workflows deliberately never cancel on `main`. No fix there.
5. **No cache on the heavy Python job** beyond the persistent runner's pip cache; Gradle already has a shared build cache.
   Path filters work (PR docs-only runs cost two minutes; the 26 s Android median is mostly the "nothing to build" case).

### 1.3 Fixes ranked by gain / effort

| # | Fix | Gain | Effort |
|---|---|---|---|
| 1 | `privacy.yml`: `push` only for `main`/tags, or `pull_request` only; same concurrency key for both | about 90 runs/day and a slot each | 0.1 day |
| 2 | `desktop-release.yml`: choose one trigger per tag (dispatch with `tag` input creates the release; tag push is skipped if a release exists) | stops double Windows+Mac runs | 0.1 day |
| 3 | Merge `Secrets`, `Licences`, `Pinned versions`, `SPEC numbers`, `What to check` into one gates job with steps (keep the "Checks result" contract) | 4 fewer slot waits per PR, p50 time to first heavy job -30 s | 0.5 day |
| 4 | Main-push Android workflows: the "build once" promotion (`build-una-volta`, steps `Riusare l'APK della PR?` / `Versione`) already exists but every sampled main-push job skipped the download and rebuilt (the step `Test, lint, APK` alone took 233-258 s). Find why `promuovibile` is false (candidates, not verified from logs: the paths of the app differ between the PR head and the merged `main` when other merges land in between; the PR artifact is gone - the repository currently holds **0** artifacts after the quota event; squash-merge versionCode rule) and fix the cause | up to 15 min of serialised Gradle per merge | 0.5 day to diagnose, 1 day to fix |
| 5 | Cancel superseded runs of the push workflows that are safe to cancel (Privacy on branches, `install-smoke`); keep `main` uncancelled | queue relief in bursts | 0.2 day |
| 6 | A third (and fourth) `eri` runner container; per-job-class labels: `eri` for light jobs, `eri-heavy` for Android/images so light gates never wait behind a 9-minute job | queue p90 253 s to roughly 60 s (estimate, not measured) | 0.5 day |
| 7 | Split Python tests per suite into a matrix of 2-3 jobs (they run in parallel only with fix 6) | 3.7 min to about 2 min | 0.5 day |
| 8 | Android: per-runner lock instead of one shared lock, once fix 6 exists and RAM is checked | parallel Android on 2 runners | 0.5 day + measuring |

**What the host can afford.** 7-day peak CPU was 85 % with a mean of 11 % (28 threads); available RAM bottomed at 14 GB of 94, with
two GPU-hungry AI services resident. A runner container is capped at 8 CPUs / 10 GB; a third raises the worst-case commitment by 10 GB,
inside the 14 GB floor but leaving little when AI jobs and a burst coincide. Recommendation: one more runner (`eri-3`), memory-limited
to 8 GB, and a 5th only if the measured p90 queue stays above 2 minutes. These runners do the PR work only while the repository is private
(see 2.2).

**Caution that shapes everything.** `pr.yml` already says: never point `CI_RUNNER` at a self-hosted runner on a public repository.
The Linux runners on the home server are exactly as exposed as a Mac would be (Section 2.2). The capacity plan is therefore a
*private-phase* plan; at the public flip, PR jobs go back to `ubuntu-24.04` (free) and the self-hosted runners keep trusted events only.

## 2. A self-hosted macOS runner

### 2.1 How it would work

- Runner software: the GitHub Actions runner for macOS arm64, registered on the repository with labels `macos-arm64` (plus
  `self-hosted`, `macOS`, `ARM64` added automatically). Install as a service via `svc.sh`, which creates a **LaunchAgent**, so it
  needs a logged-in GUI (Aqua) session: Xcode simulators, `hdiutil`/Finder scripting and code signing keychain access need it.
  Auto-login is incompatible with FileVault, which is the security trade of every always-on Mac runner.
- Jobs it would take: desktop `.dmg` (Tauri), Kotlin/Native iOS compile + the 983 shared-module tests on the iOS simulator
  (Section 201 of the SPEC), `xcodebuild` build of `apps/brain-ios` for the simulator, later `xcodebuild archive` and the
  TestFlight upload. Android stays on Linux. The simulator/GUI-dependent steps are why a hosted Mac has an edge: hosted runners
  have a GUI session, so Tauri's own `dmg` bundler (which drives Finder) works there with no `hdiutil` workaround.
- Workflow selection with a fallback: a repository variable `MAC_RUNNER` (JSON label list), exactly like `CI_RUNNER`:
  `runs-on: ${{ fromJSON(vars.MAC_RUNNER || '"macos-15"') }}`. Unset = free hosted runner on a public repository, set =
  `["self-hosted","macos-arm64"]`. One-line switch, no workflow edits, and a safe default.
- Toolchain pinning: Xcode 26.6, JDK and Android SDK in a per-runner `toolchains` directory; `build-kotlin.sh` already falls back to
  it. Cache: Gradle build cache and Kotlin/Native `~/.konan` persist on the runner and are the main reason a self-hosted Mac is
  fast (a cold Kotlin/Native build is the slow part).

### 2.2 Security on a PUBLIC repository (the central risk)

GitHub's own hardening page says self-hosted runners "should almost never be used for public repositories", because anyone can fork,
open a pull request and run code on the machine
(https://docs.github.com/en/actions/reference/security/secure-use). On a Mac that is the owner's laptop, that code runs with
the owner's files, keychain items, SSH keys and open sessions in reach.

**What does NOT work as a boundary (common mistake):**

- An `if: github.repository == ...` or `if: github.event.pull_request.head.repo.full_name == github.repository` condition **inside
  the workflow file**. On a `pull_request` event the workflow file is taken from the PR's merge ref, so a fork author edits or removes
  the `if:`, or adds a new job with `runs-on: [self-hosted, macos-arm64]`. `if:` is useful hygiene on trusted events; it is not
  protection against a hostile PR.
- Runner groups with "selected workflows": that is an **organization** feature (runner groups and their repository/workflow
  policy live in organization settings,
  https://docs.github.com/en/actions/how-tos/manage-runners/self-hosted-runners/manage-access). A personal-account repository
  is not documented to have runner groups; GitHub's page says additional groups need an organization on the Team plan and does
  not describe a workflow-level restriction, so treat that control as unverified. Moving to an organization is worth investigating
  at the flip but is not a mitigation to rely on.

**What works (and must be combined):**

1. **No self-hosted runner on `pull_request` at all.** Run PR checks on GitHub-hosted runners (free for public repositories,
   Section 4.4). Self-hosted labels appear only in workflows triggered by `push` to `main`, tags `v*` / `desktop-v*`,
   `workflow_dispatch` and `schedule`. Review every change to `.github/workflows/` as security-relevant (CODEOWNERS on that directory).
2. **Fork approval:** Settings, Actions, General, "Approval for running fork pull request workflows from contributors": choose
   **"Require approval for all external contributors"**. The three options and their meaning are documented at
   https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/enabling-features-for-your-repository/managing-github-actions-settings-for-a-repository.
   Never approve a run on a PR that touches `.github/`, build scripts or Gradle files.
3. **Never `pull_request_target` or `workflow_run` with a checkout of PR code.** GitHub: "Avoid using the `pull_request_target`
   workflow trigger if it's not necessary", and such workflows "must not explicitly check out untrusted code" (same security page).
4. **Ephemeral / just-in-time runners.** A JIT runner "performs at most one job before being automatically removed"; the same page warns that
   reusing the hardware can still expose the environment, so pair it with a clean user/VM. Registration is
   `POST /repos/{owner}/{repo}/actions/runners/generate-jitconfig` (needs repository admin;
   https://docs.github.com/en/rest/actions/self-hosted-runners). On macOS, the practical form is a launchd job that requests a JIT config
   per run, runs `run.sh --jitconfig`, then wipes the workspace. A true clean slate needs a VM per job (Tart or Apple's
   Virtualization framework), which also gives pinned Xcode images, at the cost of 1-2 days of setup and about 50 GB per image.
5. **A dedicated non-admin macOS user** (no iCloud, no Messages, not in `admin`, own keychain, no access to the owner's home), or better a
   dedicated machine. On the MacBook keep FileVault on and start the runner by hand after login (no auto-login); the dedicated Studio is
   the different case (Section 4.3).
6. **Secrets only in environments with required reviewers.** "A workflow job cannot access environment secrets until approval is
   granted by a reviewer" (security page). Signing certificates and App Store Connect keys live in an environment named `release`,
   restricted to `main`/tags, with a manual approval; any user with write access otherwise "has read access to all secrets configured in
   your repository".
7. **Network egress:** the runner Mac gets a router/VLAN rule that blocks the LAN (including the AI server and NAS) except the
   internet and the one SSH path the server needs; runner has no standing credentials to the server.
8. `GITHUB_TOKEN` minimal (`contents: read` default, already the case in `pr.yml`).

### 2.3 Is the MacBook a reasonable runner?

**Short answer: for a private repository, as a manual-dispatch helper only; for a public repository, no.**
Reasons from reading the machine (read-only): it is the owner's personal machine, the owner's account is an administrator, it has been
up 89 days, and during this study its load average touched 74 from other agent work (the 8 performance/efficiency cores are shared with
the owner's day), and a power-management assertion keeps it awake. A Kotlin/Native + Gradle build can use all 8 cores and 10 GB for
10+ minutes, which would freeze the owner's work. If used before the flip: a separate standard macOS user with the toolchain in its home,
runner started by hand for a release (not a permanent service), JIT registration per run, `workflow_dispatch` and tag only.
Do not register it until the dedicated user exists. The SSH-and-rsync build that the server does today is already the better
interim: it needs no runner and no GitHub secret on the laptop.

Expected cost on hosted runners if the Mac is not used: nothing once public (Section 4.4); while private, macOS minutes bill at about
ten times a Linux minute ($0.062/min for the standard 3-4 core runner,
https://docs.github.com/en/billing/reference/actions-runner-pricing), so one 15-minute desktop build costs under $1.

## 3. Signing and release pipelines (once the paid account exists)

Today: Android is signed in CI with a release key from repository secrets; the desktop apps ship unsigned
(`signingIdentity: "-"` ad-hoc on macOS, unsigned `.msi` on Windows); iOS is simulator-only.

### 3.1 macOS Developer ID + notarization (Tauri)

Tauri's own documentation (https://v2.tauri.app/distribute/sign/macos/) lists the variables. Notarization is required with a
Developer ID Application certificate and **free accounts cannot notarize**.

| Secret (environment `release`) | What |
|---|---|
| `APPLE_CERTIFICATE` / `APPLE_CERTIFICATE_PASSWORD` | Developer ID Application certificate as base64 `.p12` and its password |
| `APPLE_SIGNING_IDENTITY` | `Developer ID Application: <Name> (<TEAMID>)` (found with `security find-identity -v -p codesigning`) |
| `APPLE_API_ISSUER`, `APPLE_API_KEY`, `APPLE_API_KEY_PATH` | App Store Connect API key (preferred over an Apple ID + app-specific password: it is revocable and tied to a role, not a person) |
| `KEYCHAIN_PASSWORD` | random, used to create the temporary keychain |
| team id | in the identity; `APPLE_TEAM_ID` only for the Apple-ID path |

Steps in the job: decode the `.p12`, create a temporary keychain, unlock it, import with `-T /usr/bin/codesign`,
`security set-key-partition-list`, run `tauri build`, then delete the keychain in an `always()` step (essential on a self-hosted Mac,
automatic on a hosted VM). Tauri notarizes and staples when the API key variables are present. The hardened runtime and the
`com.apple.security.device.audio-input` entitlement already in `entitlements.plist` carry over, with `signingIdentity` set to the real
identity (ad-hoc `-` is what lets the entitlement apply today). Verify the result with `codesign --verify --deep --strict`,
`spctl -a -vv` and `xcrun stapler validate` as the last step of the job.

### 3.2 iOS

- **Signing mode:** automatic signing is convenient on a developer Mac; in CI use **manual signing** with an Apple Distribution certificate
  and an App Store provisioning profile in the secrets, or `-allowProvisioningUpdates` with an App Store Connect API key (Xcode then creates
  and renews profiles itself). Start with automatic + API key: fewer secrets, one place to fail.
- **Pipeline:** `xcodebuild archive` of `apps/brain-ios` with the Kotlin build phase (`embedAndSignAppleFrameworkForXcode`), then
  `xcodebuild -exportArchive` with an `ExportOptions.plist` (`method: app-store-connect`), then upload with an App Store Connect API key
  (`xcodebuild -exportArchive` with `destination` set to `upload` plus the `-authenticationKey*` flags, or `xcrun altool --upload-app`; check Apple's
  current documentation, which was not fetched for this study); fastlane (`pilot`/`upload_to_testflight`) is the alternative but adds a Ruby
  dependency to a repository that avoids third-party binaries (the Xcode project is generated by a script on purpose).
- **Build numbers:** `CFBundleVersion` must grow for every upload to the same app. Reuse the Android rule: `BRAIN_VERSION_OFFSET` +
  `git rev-list --count HEAD`, so a number is never reused and needs no counter file.
- **TestFlight:** builds can be tested for up to **90 days**, then become unavailable
  (https://developer.apple.com/help/app-store-connect/test-a-beta-version/testflight-overview); internal testers up to 100, external up to
  10,000 (external needs Beta App Review of the first build). Plan a monthly re-upload job (a scheduled `workflow_dispatch`) so the one-user
  internal build never expires.
- **Keychain sharing between ERI apps** (`KeychainSecretStorage` access group) needs the paid team id: part of the paid-account switch.
- **Bundle ids:** the existing reverse-DNS ids stay; the paid account registers the same ones.

### 3.3 Free-account path (now)

A free Apple ID gives 7-day development profiles, a maximum of three apps on a device and no TestFlight or notarization. Installing on the
owner's iPhone is a manual Xcode run from the Mac; the automatable part is `xcodebuild ... -destination 'id=<device>' -allowProvisioningUpdates`
then `xcrun devicectl device install app --device <id> <app>` and `devicectl device process launch`, which work over USB or the network once
the phone is paired and in Developer Mode. The profile expires after 7 days, so the practical routine is a weekly re-install by hand; CI cannot
do it (the phone is not reachable from a runner and the free profile cannot be provisioned without an interactive Apple ID). Do not invest
in automating this: the paid account removes the problem for 99 EUR/year.

### 3.4 Windows

| Option | Eligibility | Fit |
|---|---|---|
| Azure Artifact Signing (formerly Trusted Signing) | Public Trust for organizations in US, Canada, EU, UK, Australia, NZ, Japan, South Korea, Singapore, Switzerland, Norway, Israel; **individual developers only in the US or Canada**; needs a paid Azure subscription (free/trial refused); Basic quota 5,000 signatures per month | Best fit if there is a registered organization in a listed country; certificates are short-lived and never leave the HSM; GitHub Actions supported. Identity validation takes 1 to 20 business days. https://learn.microsoft.com/en-us/azure/artifact-signing/quickstart , https://learn.microsoft.com/en-us/azure/artifact-signing/faq (price page shows no amounts when fetched; check the portal) |
| SignPath Foundation (free for open source) | OSI-approved licence on *all* components (this repository is MIT), no proprietary code, actively maintained, released in the form to be signed, MFA for the team, published code-signing policy page, only own binaries | Free and fits once the repository is public. Open point to verify with them: build provenance (signing from a GitHub Actions build) and that Tauri's bundled WebView2 bootstrapper counts as a system library. https://signpath.org/terms |
| Classic OV/EV certificate | purchased from a CA, hardware token requirement since 2023 | expensive and awkward in CI; not recommended |

Recommendation: SignPath Foundation after the public flip (cost 0, effort 1-2 days); Artifact Signing only if an organization exists.
Neither removes SmartScreen warnings immediately: reputation builds with downloads.

### 3.5 Versions and tags across the four targets

| Target | Tag | Version source | Notes |
|---|---|---|---|
| Android | `v1.0.N` | versionName from the tag, versionCode = `BRAIN_VERSION_OFFSET` + commit count | exists, Obtainium reads it |
| Desktop | `desktop-vX.Y.Z` | `tauri.conf.json` version (0.1.4 today) | tag must equal the config version: add a check in `desktop-release.yml` |
| iOS | `ios-vX.Y.Z` (marketing version) | `CFBundleShortVersionString` from the tag, `CFBundleVersion` = offset + commit count | TestFlight builds are numbers, not releases; tag only a build you promote |
| Windows | same tag as Desktop | `.msi` product version | |

One rule keeps them independent: each prefix owns one workflow and never triggers another (`v*` must not match `desktop-v*`, as already noted in
the desktop workflow).

### 3.6 Checklist when the paid account exists

1. Enroll (99 EUR/year; an individual enrolment is enough, an organization needs a D-U-N-S number).
2. Create a Developer ID Application certificate and an Apple Distribution certificate; export `.p12`; create an App Store Connect API key
   (Developer role is enough for upload; App Manager if profiles are auto-managed).
3. Create GitHub environment `release` (reviewer = owner, branch/tag restricted), put the secrets of Section 3.1/3.2 there, nothing at repository level.
4. Register the bundle ids and the keychain access group; create the TestFlight app record.
5. Switch `desktop-release.yml` from `signingIdentity: "-"` to the real identity and add the verify step.
6. Add the iOS archive/export/upload job (manual dispatch first, then tag).
7. Add the monthly TestFlight refresh job.

## 4. The Mac Studio plan

### 4.1 Do we need it?

Honest ranking: (1) fix the hosted label and keep using GitHub-hosted macOS for the `.dmg` (free once public); (2) keep the current
SSH-and-rsync flow for iOS simulator checks; (3) buy a dedicated Mac only when iOS signed releases become routine, or hosted minutes become
the limit (Section 4.4 says they will not while the repository is public). A Mac Studio is a want, not a blocker. If one is bought:

### 4.2 Spec

Kotlin/Native + Gradle + Xcode are CPU- and RAM-bound, not GPU-bound. **A Mac mini (M4 Pro, 48 GB, 1 TB) is enough** and cheaper;
a **Mac Studio (M4 Max, 64 GB unified memory, 1 TB SSD)** buys more cores, better sustained cooling and quieter fans under a long build, which is the
reason to prefer it for an always-on machine. 32 GB is the floor (Gradle daemon 4-6 GB + Kotlin/Native + simulator + Xcode indexing); 24 GB on the
owner's laptop works but swaps under parallel work. SSD: 1 TB (Xcode with simulators, `~/.konan`, Gradle and derived data are 150-250 GB
over time; external SSD only for archives). Verify exact configurations and prices on apple.com at purchase time (the support page
fetched for this study carries no specs). Idle power of this class is a few watts to about 10 W, which is the argument for leaving it on.

### 4.3 Operations

- **Connection:** join the server's Tailscale network and let the server SSH in with a dedicated key (restricted to `command=`/port forwards
  where possible); the Mac initiates no connection into the LAN; firewall blocks everything except Tailscale and outbound internet.
  The runner talks only to GitHub.
- **Remote desktop:** screen sharing over Tailscale for setup; a headless Mac needs a **display dummy** (HDMI plug) or a virtual display so the
  GUI session has a resolution and Finder-scripted steps (Tauri's own dmg bundler) work; the `hdiutil` workaround stays as the fallback.
- **Accounts:** one admin account for the owner (not logged in), one standard `runner` user with auto-login. FileVault conflicts with auto-login
  (the Mac then needs a manual login after every reboot): on this dedicated machine accept FileVault off, because it holds no personal data, with only CI secrets
  delivered per job from the `release` environment.
- **Updates:** automatic macOS minor updates off; update in a planned window; **pin Xcode** (side-by-side `Xcode_26.6.app`, `xcode-select` in the job,
  a repository variable for the version) so a silent update never changes a release build; keep one previous Xcode for rollback.
- **Backup:** nothing irreplaceable lives on it. Back up the runner config and a short rebuild script (the setup as code, in `docs/`); signing
  certificates have their master copy in the owner's password manager, not on the Mac.

### 4.4 Cost against GitHub-hosted macOS minutes

- Standard GitHub-hosted runners in public repositories are **free** and do not use the included minutes; self-hosted is free; **larger runners
  (the `-large`/`-xlarge` labels) are billed even on public repositories**
  (https://docs.github.com/en/billing/concepts/product-billing/github-actions).
- Labels from the runner-images list (https://github.com/actions/runner-images): macOS 26 arm64 `macos-26` / `macos-latest`; macOS 15 arm64 `macos-15`; the
  `-xlarge` variants and Intel `-large` are the paid ones; the macOS 14 image retires 2026-11-02, matching the unsupported-configuration error
  seen on `desktop-release.yml`.
- Private repository price today: $0.062/min for macOS 3-4 core vs $0.006 for Linux (https://docs.github.com/en/billing/reference/actions-runner-pricing).
  A monthly pace of 20 desktop builds + 20 iOS builds of 15 minutes is 600 minutes, about 37 USD a month while private, and 0 once public.
- A Mac Studio (a purchase in the low thousands of EUR; check apple.com) therefore never pays back on minutes alone; the case for it is speed (warm Kotlin/Native caches,
  one-minute starts), signing on a machine you control, and independence from GitHub's macOS image retirements.
- Artifact storage is a separate cause of failed runs: the free plan holds 500 MB of artifacts (shared with Packages) and 10 GB of cache per repository
  (same billing page); at measurement the repository held 0 artifacts and 171 MB of cache, i.e. the quota event emptied everything, which is also why PR APKs could not be promoted. Short retention (`retention-days: 3` for PR APKs, which only need to live until the merge) keeps it under 500 MB; hardware does not help.

## 5. Phased plan

| Phase | Work | Days |
|---|---|---|
| **Do now (private repo)** | Cancel the six zombie queued runs (admin action, 5 min); fix 1, 2, 3 and 5 of Section 1.3; `macos-15` label for the `.dmg` job; `MAC_RUNNER` variable pattern; short artifact retention | 1.5 |
| | Third `eri` runner and job-class labels (fix 6), Python test matrix (fix 7) | 1 |
| | Per-app main-push Android reuse (fix 4) and per-runner Gradle lock (fix 8) | 2-3 |
| | Write the macOS runner hardening runbook and a dedicated `runner` user on the MacBook (only if a manual-dispatch helper is wanted) | 0.5 |
| **Before the public flip** | Move PR jobs to `ubuntu-24.04` (free); keep `eri` runners on push/tag/dispatch only; "require approval for all external contributors"; CODEOWNERS on `.github/`; consider moving the repository to an organization for runner groups | 1 |
| **When the Apple account is paid** | Section 3.6 checklist: Developer ID signing + notarization, iOS archive and TestFlight upload, monthly refresh | 3-4 |
| **After the flip** | SignPath Foundation application and Windows signing step | 1-2 |
| **When a Mac Studio exists** | Install runner (JIT launchd), pin Xcode, display dummy, Tailscale, firewall, move release jobs (`MAC_RUNNER` set), keep hosted as fallback | 2 |

### Risks

- A self-hosted runner reachable from a public PR is remote code execution on the home network; every mitigation above is mandatory, none is optional.
- The workflows are changing while this is written: re-read `_android-app.yml` before touching the lock.
- Notarization and Apple review rules change; check Apple's pages when enrolling.
- Hosted macOS images retire yearly (macOS 14 this month); pin labels in one variable.
- A third runner competes with AI services for RAM (14 GB floor measured); use memory limits.

### Not worth doing

- Registering the owner's MacBook as a permanent runner, or any self-hosted runner on `pull_request` of a public repository.
- Automating the 7-day free-account iPhone install in CI.
- A second Mac for CI, fastlane, or a commercial EV certificate before there are users to protect.
- Running Android builds on more runners without first removing the single shared lock.
- Bigger hardware for the Linux side: 7-day mean CPU is 11 %; the queue is a scheduling problem, not a capacity one.
