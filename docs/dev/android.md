# Android apps

The apps live in `apps/brain-android/`. It is one Gradle build: Kotlin
Multiplatform `core:*` libraries, plus the Android apps (ERI Brain, Chat, Note,
Task, Phone, Messaggi and the Android Auto app) that talk to brain-assist. The full status table, the design choices and per-app notes are
in [`apps/brain-android/README.md`](../../apps/brain-android/README.md), which
is in Italian. The client–server contract is
[`docs/brain-assist/SPEC.md`](../brain-assist/SPEC.md) (§1–§2, plus the
per-feature sections).

## Modules

```
androidApp (ERI Brain) ──► core:assist, core:onboarding, core:designsystem, core:brainshell, core:today
app-chat   (ERI Chat)     ──► core:onboarding, core:designsystem, core:network
app-notes  (ERI Note)     ──► core:onboarding, core:designsystem, core:network
app-tasks  (ERI Task)     ──► core:onboarding, core:designsystem, core:network

core:onboarding   (Android) ──► core:network, core:designsystem
core:designsystem (Android) ──► core:model
core:assist       (KMP)     ──► core:network, core:model
core:network      (KMP)     ──► core:model
core:model        (KMP)     ──► kotlinx.serialization only
```

| Module | What goes there |
|---|---|
| `core:model` | REST/WS models (SPEC §1.2/§1.3), `BrainJson`, pure parsers, the `KeyValueStorage`/`SecretStorage` interfaces |
| `core:network` | `BrainApi` and `AssistSocket` (Ktor/OkHttp), `ProfileStore`, Keystore-backed storage, `brain://` links |
| `core:assist` | Assistant logic: text turns and device actions, voice, screen context, local routing, car |
| `core:designsystem` | `BrainTheme`, components, `MarkdownText` |
| `core:kanban` | ERI Board (SPEC §778): the shared Kanban contract (rank, move, delta) read by `shared/board-golden/board.jsonl` in Python, JS and Kotlin, and its Compose renderer; used by Progetti in ERI Brain and ERI Task |
| `core:files` | ERI Files app contract (S0, `docs/dev/eri-files-app.md`): server models, `FilesBackend` + `Capabilities`, name rules, repository, restart-safe upload queue, `FakeBackend`; no UI and no HTTP client yet |
| `core:financeui`, `app-finance` | ERI Finance app (`docs/dev/eri-finance-app.md`): standalone screens over `core:finance`, demo mode, FLAG_SECURE host; release off |
| `core:mail`, `core:mailui`, `app-mail` | ERI Mail on the phones (M4a, `docs/dev/eri-mail-app.md`): the unified-inbox client, the sealed offline cache with its size setting, the outbox of archive / star / read, the device snooze, the screens, the app lock; release off |
| `core:onboarding` | Token/QR onboarding, profile sharing between apps |
| `androidApp` | ERI Brain: the full app and the Assist overlay (`VoiceInteractionService`) |
| `app-chat`, `app-notes`, `app-tasks` | ERI Chat, ERI Note (Nextcloud Notes, offline-first), ERI Task (CalDAV via `/v1/tasks`, offline-first) |

Rules:

- **`commonMain` is platform-free.** No `android.*` or `java.*` in KMP
  modules; `PureCommonMainTest` enforces this. Only the Android target is
  enabled in the platform-free modules checked by that test, and the iOS apps (`app-ios-*`) build on the same `core:*`.
- **Apps never depend on each other.** At runtime they talk only through
  intents (for example, profile sharing behind a `signature` permission).
- **Convention plugins.** `build-logic/convention` provides
  `brain.android.application`, `brain.android.library` and
  `brain.kmp.library`: compileSdk 36, minSdk 31, targetSdk 36, Java 17,
  shared signing, R8 for release. A new module applies one of them and
  declares only its namespace and dependencies.
- **No personal values in code.** The server URL, app names, application ids
  and the assistant's name come from Gradle properties or environment
  variables (`setting(...)` in the app `build.gradle.kts` files):
  - `brain.defaultServerUrl` / `BRAIN_DEFAULT_SERVER_URL`
  - `brain.assistantName`
  - `brain.chat.appName`
  - `brain.<app>.applicationId`

  The assistant's name also comes from the server (`/v1/me` →
  `assistant_name`). A fork sets these values; it does not edit the code.
- **Package names** are `io.github.enricof64.eri.shared.*` (the name predates the
  module split). Moving code between modules did not rename packages. Since old PR 384
  application ids and packages are `io.github.enricof64.eri[.chat|.notes|.tasks]`; do not change them again, installed apps only
  upgrade while the id stays the same.
- **Read server responses tolerantly.** Use `ignoreUnknownKeys`, accept ids as
  numbers or strings, and accept a bare list or `{results: […]}`. An installed
  app must not break when the server adds a field.
- **No Firebase/GMS.** Push goes through UnifiedPush (ntfy). Secrets use
  AES-GCM with a key in the Android Keystore, and backup is disabled.

## Build and test locally

You need JDK 17 and an Android SDK with `platforms;android-36` and
`build-tools;36.0.0` (the same packages CI installs). Run Gradle from
`apps/brain-android/`:

```bash
cd apps/brain-android
./gradlew --no-daemon \
  :core:model:testDebugUnitTest :core:network:testDebugUnitTest \
  :core:assist:testDebugUnitTest :core:onboarding:testDebugUnitTest \
  :app-tasks:testDebugUnitTest :app-tasks:lintDebug :app-tasks:assembleDebug
```

`.github/android-apps.json` lists exactly the tasks CI runs for each app (including the Phone, Messaggi and Auto apps, not in the table below); use
the ones for the app you touched.

| App | Workflow | Tests | Lint |
|---|---|---|---|
| ERI Brain | `android-apk.yml` (also main for all apps) | `:core:{model,network,assist,onboarding}:testDebugUnitTest :androidApp:testDebugUnitTest` | `:androidApp:lintDebug :core:{onboarding,designsystem,model,network,assist}:lintDebug` |
| ERI Chat | `android-chat-apk.yml` | core model/network/assist/onboarding + `:app-chat:testDebugUnitTest` | `:app-chat:lintDebug` + core onboarding/designsystem/model/network/assist |
| ERI Note | `android-notes-apk.yml` | core model/network/onboarding + `:app-notes:testDebugUnitTest` | `:app-notes:lintDebug` + core onboarding/designsystem/model/network/assist |
| ERI Task | `android-tasks-apk.yml` | core model/network/onboarding + `:app-tasks:testDebugUnitTest` | `:app-tasks:lintDebug` + core onboarding/designsystem/model/network |

ERI Chat, ERI Note and ERI Task also build the R8 release (`:<app>:assembleRelease`)
as a check.

**In a container.** Most of the project is developed on a server, without
Android Studio. Any image with JDK 17 and the Android command-line tools works:
for example `eclipse-temurin:17-jdk` plus `cmdline-tools` and the packages
above. Mount a persistent SDK and a Gradle cache so that runs after the first
are fast:

```bash
docker run --rm -e ANDROID_HOME=/sdk -e ANDROID_SDK_ROOT=/sdk -e LANG=C.UTF-8 \
  -v "$HOME/android-sdk:/sdk" -v "$HOME/.gradle:/root/.gradle" \
  -v "$PWD/apps/brain-android:/src" -w /src android-dev ./gradlew --no-daemon <tasks>
```

`ANDROID_SDK_ROOT` must be set as well as `ANDROID_HOME`. If several builds can
run at once on one machine (CI runners and you), serialise them with `flock`
on a shared lock file, as the CI does. Two Gradle daemons on one machine are
slow, and two emulators are worse.

Emulator tip: to test the Assist overlay, make the debug build the assistant
and press the assist key:

```bash
adb shell cmd role add-role-holder android.app.role.ASSISTANT <debug applicationId> 0
adb shell input keyevent KEYCODE_ASSIST
```

## CI, versions and signing

The steps are in `.github/workflows/_android-app.yml`; apps, tasks and path
filters in `.github/android-apps.json`. On a PR, `pr.yml` builds every touched
app in ONE job and one Gradle run, after the fast gates: a change to `core/`,
`build-logic/` or `gradle/` rebuilds every app, and a change inside one app
rebuilds only that app. On `main`, each app has a small caller workflow
(`android-*-apk.yml`) that promotes the PR's APK or rebuilds it. On the
self-hosted runners the Android SDK is pre-provisioned read-only at
`/opt/android-sdk` and the Gradle build cache is shared by the runners.

The steps are: unit tests, lint, `assembleDebug` (plus `assembleRelease` as a
check where enabled), and an artifact named `<apk_prefix>-<versionName>-debug.apk`.

- **Versioning** is automatic. Never edit it by hand.
  - `versionCode = BRAIN_VERSION_OFFSET + git rev-list --count HEAD` of the
    built commit (so the checkout uses `fetch-depth: 0`).
    `BRAIN_VERSION_OFFSET` is a repository variable, default `0`.
  - `versionName = 1.0.<versionCode>`.
  - A repository whose history starts over (a fresh clone published as a
    new repo) must set `BRAIN_VERSION_OFFSET` above the last versionCode it
    published, or the apps stop updating: Android compares the versionCode,
    the publish script and Obtainium compare the versionName. Without it a
    main build stops below the floor in the «Versione» step (663).
  - Both are passed as `-Pbrain.versionCode` / `-Pbrain.versionName`.
  - Android refuses an update whose versionCode is lower, and the workflow
    checks this.
- **Signing.** Every app is signed with **the same key**, so updates install
  in place and the apps can share a profile. The key is looked up in this
  order:
  1. the CI secret `BRAIN_DEBUG_KEYSTORE_B64` (plus `BRAIN_KEYSTORE_PASSWORD`,
     `BRAIN_KEY_ALIAS`, `BRAIN_KEY_PASSWORD`), or `BRAIN_KEYSTORE_PATH`
     locally;
  2. AGP's own per-machine debug key (`~/.android/debug.keystore`). A fork's APKs
     then cannot update the published ones, which is expected. There is no committed
     `keystore/debug.keystore` fallback.

  Debug builds do **not** run `LocalBrainService` (it answers over the brain cache)
  unless you pass `-Pbrain.debug.localBrain=true`; release builds always run it, for
  allowlisted packages only.

  A build on `main` without the secret **fails** on purpose. Never commit a
  keystore, and never rotate the published key.
- **Build once.** A PR's APKs are kept on the runners' shared drop folder
  (`.pr/<N>/<app>/`; not as a GitHub artifact: one APK is ~170 MB, a core
  change builds five, and the free plan's 500 MB artifact quota made every
  upload fail, so nothing was ever promoted before 2026-11-15; hosted runners
  still fall back to an artifact `<artifact>-pr<N>`). On merge, if
  the app files are identical to the PR head, that APK is promoted instead of
  rebuilt (`.github/scripts/build-una-volta.sh`). The promoted file's name
  carries the versionCode, and main checks it against the versionCode its own
  checkout computes; a mismatch falls back to a normal build rather than
  failing main. Not theoretical: on 2026-11-02 (PR #94) the PR run's own
  checkout undercounted `git rev-list --count HEAD` as 1 instead of 222
  (shallow-clone state left over on a reused self-hosted runner workspace),
  so its APK carried versionCode 1001 instead of the 1222 main expected.
  Promotion also needs `count(main^1) < count(head) <= count(main)` so
  versionCodes never go down: after a squash that holds only for a PR that is
  up to date with main and has one commit (2 of 4 sampled PRs). With several
  apps touched by one merge a single Gradle run builds them all, no promotion.
- **On main** one workflow, `android-apk.yml` (`apps: auto`), builds the apps
  a merge touches in ONE job. The per-app workflows `android-{chat,notes,tasks,
  phone}-apk.yml` are manual (`workflow_dispatch`) only. They used to fire five
  at a time, each holding a runner while queueing on the host build lock.
- **Distribution.** The debug APKs are fetched from the CI artifacts or the
  runner's drop folder, and installed with Obtainium, which matches the
  `<apk_prefix>-([0-9.]+)` file name.

## Release build (signed)

The release build is the R8 build (`assembleRelease`). It is minified, has no
`.debug` in its applicationId and has its own signature permissions. It
installs next to the debug apps and never updates them.

**The release key** is separate from the debug key and is never stored in the
repo. Every app uses the same release key. Once an APK signed with it is
published, the key must never change. Keep a backup of the keystore and its
passwords off the build machine. Gradle reads the key from the environment or
from `-P` properties:

| Environment | Gradle property | Notes |
|---|---|---|
| `BRAIN_RELEASE_KEYSTORE_PATH` | `brain.release.keystore.path` | keystore file (PKCS12 or JKS) |
| `BRAIN_RELEASE_KEYSTORE_PASSWORD` | `brain.release.keystore.password` | required with the path |
| `BRAIN_RELEASE_KEY_ALIAS` | `brain.release.key.alias` | required with the path |
| `BRAIN_RELEASE_KEY_PASSWORD` | `brain.release.key.password` | optional, defaults to the store password |

If the path is set but a value is missing, the build fails. If the path is not
set, the release APK is built **unsigned** (`*-release-unsigned.apk`). That is
what the PR checks build. To install an R8 build on a test phone, add
`-Pbrain.release.signWithDebugKey=true`, which signs the APK with the debug
key. **Never publish** an APK built that way.

**Building it.** This is the manual route; the normal one is the `android-release.yml` workflow below. Start from a clean checkout of the commit you release. Use a
container like the one above, and pass the version numbers CI would compute:

```bash
cd apps/brain-android
CODE=$(git rev-list --count HEAD)
docker run --rm -e ANDROID_HOME=/sdk -e ANDROID_SDK_ROOT=/sdk -e LANG=C.UTF-8 \
  -e BRAIN_RELEASE_KEYSTORE_PATH=/keys/release.p12 \
  -e BRAIN_RELEASE_KEYSTORE_PASSWORD -e BRAIN_RELEASE_KEY_ALIAS \
  -v "$HOME/android-sdk:/sdk" -v "$HOME/.gradle:/root/.gradle" \
  -v /path/outside/the/repo/keys:/keys:ro \
  -v "$PWD:/src" -w /src android-dev ./gradlew --no-daemon \
  -Pbrain.versionCode="$CODE" -Pbrain.versionName="0.1.$CODE" \
  :androidApp:assembleRelease :app-chat:assembleRelease \
  :app-notes:assembleRelease :app-tasks:assembleRelease
```

The APKs are written to `<module>/build/outputs/apk/release/`. Check the
signature before you hand them out. All four must show the same certificate
digest:

```bash
$ANDROID_HOME/build-tools/36.0.0/apksigner verify --print-certs <apk>
```

**Publishing a release (CI).** `.github/workflows/android-release.yml` is started **by hand only**
(`workflow_dispatch`): a pushed tag starts nothing, so nobody can release every app with a stray
tag. Owner rule: only the apps that were actually updated get a new version and a release.

```bash
gh workflow run android-release.yml            # apps=auto, bump=patch, channel=dev (pre-release)
gh workflow run android-release.yml -f apps=chat,note -f bump=minor -f channel=stable
gh workflow run android-release.yml -f apps=all
```

1. **Plan** (job `plan`, no secrets, no `release` environment, plain ubuntu).
   `.github/scripts/release-plan.py` finds, per app, its last tag `<app>-vX.Y.Z` (highest version)
   and the commit it points to, diffs that commit against the dispatched one and asks
   `android-affected.py` whether the change reaches the app: one of its Gradle modules or declared
   inputs is in the reverse closure of the change. Docs, server code, specs, CI, recipes and other
   apps do not count; a shared `core/*` module counts for every app that depends on it; a global
   input (build-logic, `gradle/`, the catalog...) or a file the analysis cannot place means all.
   An app with no tag yet is released (first release). The job summary lists per app: last tag,
   changed files, affected yes/no and why (the module and the first changed file), next version.
   **If no app is affected the run ends green with "nothing to release"**: the `release` job is
   skipped, nothing is built.
2. **Version per app.** Next version = the app's last version with the patch raised (input `bump`
   `patch|minor|major`); a first release takes the highest version of any app, or `1.0.0`. The
   optional input `tag` (`v1.2.0`) forces one version for every released app and must be higher
   than each app's last version. versionName = that version; versionCode stays global
   (`BRAIN_VERSION_OFFSET` + `git rev-list --count HEAD`). A skipped app keeps its installed
   version, so Obtainium sees no update for it.
3. **Build and publish** (job `release`, `release` environment). Apps are built with
   `assembleRelease` (one Gradle run per distinct versionName), signed with the release key from
   the repository secrets `BRAIN_RELEASE_KEYSTORE_B64`, `BRAIN_RELEASE_KEYSTORE_PASSWORD`,
   `BRAIN_RELEASE_KEY_ALIAS` and optionally `BRAIN_RELEASE_KEY_PASSWORD`, and attached to their own
   GitHub Release as `eri-<app>-<ver>.apk` + R8 mapping + `SHA256SUMS`. Before publishing it checks
   with `apksigner` and `aapt2` that each APK has one non-debug signer, the same certificate for
   all (and the one in the variable `BRAIN_RELEASE_CERT_SHA256`, when set), no `.debug` package and
   the expected versionCode/versionName. Missing secrets fail the job before the build: a release
   is never unsigned or debug-signed. Release APKs are generic: `BRAIN_DEFAULT_SERVER_URL` and
   `BRAIN_ASSISTANT_NAME` are not applied.

**One Release per app.** Tag `<app>-v<version>` (`chat-v1.1.24`; prefixes `brain`, `chat`, `note`,
`task`, `phone`, `messaggi`, `files`, `finance`, `mail`, `archive`), title `ERI Chat 1.1.24`, assets `eri-chat-1.1.24.apk`, its R8 mapping
and a `SHA256SUMS`. The plain `v1.1.N` tag is not created (the old `v1.1.x` releases stay as they
are and are not read by the plan). Every tag is checked before the first is created.
`apps` also takes `all` or a comma list of `brain,chat,note,task,phone,messaggi,files,finance,mail,archive`; those apps are
released whether or not they changed. The planner is reusable for other platforms:
`release-plan.py --platform android|ios --apps-json FILE --tag-scheme '{prefix}-v{version}'`
prints the JSON plan (`.github/scripts/release-plan.py --help`). Tests:
`tests/test_release_plan.py`, `tests/test_android_release_carry.py`, `tests/test_android_affected.py`.

**Channels (stable and dev).** Same app, same package name, same signing key, same tag and version
scheme: only the GitHub Release flag differs. A **dev** release is a GitHub *pre-release*; a **stable**
release is a normal one. The `android-release.yml` input `channel` is `dev` by default, so nothing reaches
everyone by accident, and the first line of the release notes says `Channel: dev (pre-release)` or
`Channel: stable`. Obtainium and similar trackers skip pre-releases unless asked, so everyone gets stable
and only people who opt in get dev. To follow dev, open the app's entry in Obtainium and turn on
**Include prereleases**. The workflow `android-promote.yml` (gated by the `release` environment like the release job; a dispatch from `main` is allowed by its deployment policy) promotes a tested dev release without rebuilding it, and can pull a bad
stable back to dev:

```
gh workflow run android-promote.yml -f app=chat -f version=1.1.25
gh workflow run android-promote.yml -f app=chat -f version=1.1.25 -f channel=dev
```

Every release published before channels existed is stable.

**Obtainium (per app, once).** User-facing guide: [docs/guide/obtainium.md](../guide/obtainium.md). Checked in Obtainium's source (`github.dart`,
`apps_provider_updates.dart`): the version of a GitHub release is its tag (or its title),
the update test is «installed versionName differs from that string», and nothing is read
from the APK. So set, for each of the nine entries:

| Setting | Value |
|---|---|
| Filter links by regex (older builds: Filter APKs by regular expression) | `^eri-chat-` (and `brain`, `note`, `task`, `phone`, `messaggi`, `files`, `finance`, `mail`, `archive`) |
| Fallback to older releases | on (the newest release is often another app's) |
| Version regex (older builds: Trim version string with RegEx) | `\d+\.\d+\.\d+` (`chat-v1.1.21` and `1.1.21` then match) |
| Reconcile version string with version detected from OS | on (default) |

Add **Include prereleases** only to follow the dev channel. Each app's Obtainium entry sees only its own releases moving, so an app that was not updated
shows no update.

**What is pinned.** The repo pins every version: Gradle in
`gradle-wrapper.properties` (with its SHA-256), AGP and Kotlin in
`gradle/libs.versions.toml`, and the compile and target SDK in `BrainBuild.kt`.
The versionCode comes from the commit, never from the clock. The APK carries
no Google-encrypted dependency block (`dependenciesInfo.includeInApk = false`),
which F-Droid requires.

## Adding a feature or a module

1. **Contract first.** If the app needs a new endpoint or WebSocket message,
   add it to brain-assist and to the SPEC in the same PR (see
   [brain-assist-tools-and-agents.md](brain-assist-tools-and-agents.md)).
2. **Put logic where it can be tested.** Pure parsing, view-model reducers and
   decision logic go in `core:*` (`commonMain`) or in plain Kotlin classes,
   with unit tests. Network tests use Ktor's `MockEngine`. No test touches a
   real server.
3. **A new module** applies a convention plugin and is `include`d in
   `settings.gradle.kts`. Add its test and lint tasks to the `test_tasks` /
   `lint_tasks` of every app workflow that depends on it.
4. **A new app**:
   - a module `app-<x>` with its own `brain.<x>.applicationId` / `appName`
     properties;
   - a caller workflow `android-<x>-apk.yml` (copy `android-tasks-apk.yml`:
     paths, excludes, `module`, `apk_prefix`, `artifact`, tasks);
   - an exclusion of `apps/brain-android/app-<x>/**` in the **other** apps'
     path filters;
   - an icon in `design/icons/`.
5. **Be honest about status.** Keep the README's "compiles / tested /
   executed" distinction. "Executed" means it really ran, on an emulator or a
   device, and you say which one.

## Android reference screenshots (visual parity with iOS)

`./gradlew recordParityShots -Pparity.out=/abs/dir` renders the real Compose screens of the four apps on the JVM (Roborazzi + Robolectric
native graphics, no emulator) at 402x874 dp / 3x, light and dark, English and Italian. The tests sit in `src/testDebug/**/parity/` and are
excluded from normal `testDebugUnitTest` runs; the `android-parity-shots` workflow (workflow_dispatch) does the same on a runner. See
`docs/design/2026-11-16-ios-android-visual-parity.md` for how the iOS side is shot and what the pictures show.

Large-font check: add `-Pparity.fontScale=2.0` (or the `font_scale` input of the workflow) to render the same shots at system font scale 2.0;
the files get a `-fs2.0` suffix. Covered: Brain (`androidApp`), Chat, Files, Messaggi, Phone, Notes, Tasks. Mail has its own env-gated
shots (`MAIL_SHOTS_DIR=... MAIL_SHOTS_FONT_SCALE=2.0 ./gradlew :app-mail:testDebugUnitTest --tests '*MailShotsTest'`). Finance has no
screenshot tests yet, so it is not covered. Nothing of this runs in the normal test path.

### UI literal ratchet

`DesignLiteralGuardTest` (in :core:designsystem) fails on any new raw `RoundedCornerShape(N.dp)` / `fontSize = N` outside the design
system: use the `BrainType` roles and `Radii` tokens. Existing literals are counted per file in `core/designsystem/ui-literals-baseline.txt`,
which may only shrink; after removing literals, lower it with `UI_LITERALS_UPDATE=1 ./gradlew :core:designsystem:testDebugUnitTest
--tests '*DesignLiteralGuardTest'` (refuses to write a baseline that grows). A deliberate exception carries `// literal-ok` on its line.
