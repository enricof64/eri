# Publish only the apps that changed: per-app tags, versions and releases

Status: **design proposal, 2026-12-05; implemented since for Android and iOS** (2026-12-16 and after): `android-release.yml` plans per app with `.github/scripts/release-plan.py` and tags `<app>-vX.Y.Z`; `ios-testflight.yml` tags `ios-<app>-vX.Y.Z`. Read what follows as the original reasoning; the workflows are the truth.

Original status: **design proposal, 2026-12-05**. Documentation only: no workflow, code or tag is changed. Every statement is marked **[code]** (read in this repository at `b8863ae69`), **[web]** (read online 2026-12-05) or **[unverified]**.

> **Update 2026-12-12.** The per-app Release part (section 3, 4 and 5) is implemented in `android-release.yml`: one Release per built app, tag `<app>-vX.Y.Z`, no carried-forward APKs. Obtainium's open points are now read in its source (`github.dart`, `apps_provider_updates.dart`): the version string of a release is its tag (or its title), the update test is «installed versionName differs», and the *Trim version string with RegEx* setting makes `chat-v1.1.21` equal to `1.1.21`; the sort is by the version found in the tag name, so tag families mix correctly. The affected-app detection (section 2), the server minimum client (section 6) and the iOS wrapper are **not** done. Settings per app: `docs/dev/android.md`, «Obtainium».

## Riepilogo in italiano

Oggi ogni release `v1.1.N` ricostruisce e ripubblica tutte e sei le app Android con una sola versione. Proposta: ogni app ha il proprio tag (`chat-v1.1.8`) e la propria release con un solo APK.
Le app da ricostruire si calcolano dal grafo dei moduli Gradle (chiusura inversa delle dipendenze `project(":...")`), con ripiego «nel dubbio, costruisci tutto».
Obtainium regge se su ogni app si attivano il filtro sul titolo e «fallback to older releases»; la stringa di versione va provata prima su un repo di prova.
Il server non ha oggi nessun controllo di versione minima del client: serve un'intestazione `X-ERI-App` e una soglia `ASSIST_MIN_CLIENT`, morbida (banner) di norma e rigida solo per le rotture.
Migrazione in 6 PR piccole, circa 35 ore. Cinque decisioni al proprietario, in fondo.

## 1. What exists today **[code]**

**The six Android apps** (`apps/brain-android/settings.gradle.kts`, catalog `.github/android-apps.json`): ERI Brain (`:androidApp`, app key `second-brain`, APK `eri-brain-*`), ERI Chat (`:app-chat`), ERI Note (`:app-notes`), ERI Task (`:app-tasks`), ERI Telefono (`:app-phone`), ERI Message (`:app-messaggi`). Four iOS apps use the same shared modules (`:app-ios-brain|chat|note|task`, Xcode projects in `apps/brain-ios`). Desktop is a separate Tauri build (four products, one `desktop-v*` tag, `desktop-release.yml`) and is **out of scope**.

**Shared modules** (`:core:*`): `model`, `network`, `assist`, `designsystem`, `chatui`, `onboarding`, `push`, `sync`, `store`, `notes`, `tasks`, `phone`, `today`, `kanban`, `messaggi`, `wiki`, `brainshell`. Direct `project(":core:x")` edges are declared in each `build.gradle.kts` (no typesafe accessors found, no `srcDir` outside the module; `shared/board-golden` is the one known outside input, listed in the catalog paths of Brain and Task). Example: Chat reaches `chatui`, which reaches `wiki`, `tasks`, `kanban`, `today`; Telefono reaches only `assist`, `designsystem`, `network`, `onboarding`, `phone`.

**Release today.** `android-release.yml` runs on a pushed tag `v*` or by dispatch. It builds **every** module of the catalog with `assembleRelease` (the catalog flag `release:false` only affects PR tasks). versionCode = `BRAIN_VERSION_OFFSET + git rev-list --count HEAD`; versionName = the tag without `v`. It signs all APKs with one release key (repository secrets), verifies signature, package, versionCode and name, then makes one GitHub Release with six APKs, six R8 mappings and `SHA256SUMS`. `v1.1.7` (2026-12-04) has exactly these 13 assets. Nothing in the repo creates the `v1.1.N` tags: they are pushed by hand or by an agent **[unverified who]**.

**"What to build" today.** `pr.yml` computes a coarse `android` flag; `_android-app.yml` step "Which apps" asks, per app, `git diff` over the `paths` and `:(exclude)` lists in `android-apps.json`. Those lists are hand-written and coarse: Telefono rebuilds on any change under `apps/brain-android` except a few excluded directories, so a `core/wiki` change rebuilds Telefono although it does not depend on it. On `main`, `android-apk.yml` builds the touched apps and, for a single app, **promotes** the PR's APK ("build once"). Promotion covers **debug** APKs only; the release workflow always rebuilds from scratch.

**Side effects of a `v*` tag.** `publish.yml` (images), `images-arm64.yml` and `privacy.yml` also start on `v*`. The tag ruleset in `scripts/public-launch.sh` protects only `refs/tags/v*` and `desktop-v*`.

**iOS.** `apps/brain-ios/scripts/testflight.sh <brain|chat|note|task> <archive|export|check|validate|upload>` is already per app. Build number = minutes since 2026-01-01 UTC. `ERI_MARKETING_VERSION` is optional and defaults to the generator's `0.1.0`: today the visible iOS version is **not** tied to any tag. `upload` needs `ERI_UPLOAD_OK=1` (`docs/dev/testflight.md`). Nothing detects which iOS apps changed.

**Server compatibility.** I found **no minimum-client-version gate** in `brain-assist` (searched for min/client version/426/upgrade). The WebSocket `hello` carries `app_version` (Android sends `BuildConfig.VERSION_NAME`) but the server never reads it; HTTP calls carry no app/version header. Compatibility today rests on one rule written in the specs: additive wire changes, "released apps keep working with the old fields" (SPEC §839.1 adds `reasoning_options_detail` next to the old fields; §842 follows the same pattern).

## 2. Affected-app detection

**Options.** (a) Path filters per app (today): simple, hand-maintained, drifts in both directions. (b) **Gradle module graph**: the real dependency set.

**Recommendation: (b), computed statically.** A small script `.github/scripts/android-affected.py` reads every `build.gradle.kts`, extracts `project(":x")` edges, builds the reverse closure and maps changed files to modules by directory. It needs no JVM and no Gradle (seconds; usable in `precheck.sh` and on every PR). Rules:

- A file in a module directory marks that module and everything that transitively depends on it. Markdown is ignored (as today).
- **Global inputs build all**: `build-logic/`, `gradle/`, `gradle.properties`, `settings.gradle.kts`, root `build.gradle.kts`, the version catalog, `.github/gradle/`, the build and release scripts.
- **Declared extra inputs**: the catalog gets an `inputs` list per module for files outside the module (today `shared/board-golden`).
- iOS apps use the same graph over `:app-ios-*` plus their Swift directory `apps/brain-ios/<App>` and `Shared/`.

**Exact failure mode if a dependency is missed.** The app is judged unchanged, so it is **not rebuilt and not re-released**: users keep an APK built against the old shared code while the server and the other apps moved on. It is silent (no red check) and shows up only as a behaviour difference. Typical causes: a dependency declared in a form the parser does not read (`api(projects.core.x)`, a convention plugin adding a project), a file read from outside the module, a new module directory the script does not know.

**Safety nets ("when in doubt build all").** (1) A changed file under `apps/brain-android/` that is in no known module directory, a parse error, or any `project(` occurrence the parser did not match: build **all**. (2) A verifier, run on PRs that touch a `build.gradle.kts`, compares the static graph with `./gradlew :<module>:dependencies` for every app; a difference fails the PR. (3) A manual `all` input on the release workflow.

## 3. Tags and versions

- **Tag** `<app>-vX.Y.Z`, with `<app>` the APK prefix: `brain-`, `chat-`, `note-`, `task-`, `phone-`, `messaggi-` (e.g. `chat-v1.1.8`). The tag is the single source of the **versionName** (as today: `v1.1.8` gives `1.1.8`); there is no version file to edit.
- **Next version** = the app's last tag with patch +1; minor/major by a workflow input. **Seed:** create `<app>-v1.1.7` on the commit of `v1.1.7`, so every installed app keeps a continuous version.
- **versionCode stays global**: `BRAIN_VERSION_OFFSET + commit count`. Android needs it to rise per package; it still does, with gaps. The `FLOOR` guard is unchanged.
- **Release** per tag: title `ERI Chat 1.1.8`, assets `eri-chat-1.1.8.apk`, `mapping-eri-chat-1.1.8.txt`, its own `SHA256SUMS`. One signing key, the same verification steps, run per app.
- **iOS** uses the same product version: `ERI_MARKETING_VERSION` = the latest tag version of that app (the owner's rule); the build number stays minutes since 2026-01-01.
- The tag ruleset needs the six new patterns (`refs/tags/<app>-v*`), otherwise the tags can be moved or deleted. Because `chat-v1.1.8` does not match `v*`, Android tags **stop starting** `publish.yml`, `images-arm64.yml` and `privacy.yml`; see decision 4.

## 4. Workflow changes (described, not implemented)

**Release workflow.** Keep the steps of `android-release.yml`. Add a first job `plan`: input `apps` (`auto` | list | `all`), run `android-affected.py` against **each app's own last tag** (not the previous commit), output the app list and the next tags. A second job builds the set in one Gradle invocation (`:<m>:assembleRelease` for the chosen modules only), loops the existing verify step over those apps, creates each tag on the built commit (the current "tag exists on another commit" guard stays) and uploads one APK per release. The trigger moves from "push `v*`" to **dispatch first**, automatic on merge later. Pushing a single `<app>-v*` tag builds that app only.

**PR "build once" step.** `_android-app.yml` "Which apps" calls the same script instead of the `paths` and `:(exclude)` lists, so the PR, `main` and the release agree on what an app depends on. Debug-APK promotion is unchanged. The release is not promoted from the PR (R8, release key); building only the affected apps already removes most of the cost.

## 5. Obtainium

**Verified [web: Obtainium source `lib/app_sources/github.dart`, 2026-12-05].** Obtainium reads `/releases?per_page=100`, sorts (default `smartname-datefallback`) and takes the **newest** release that passes the filters. A release with no APK matching the *APK regex* is skipped; with **"Fallback to older releases" off**, the search **stops** at the first such release; with it on, it continues to older ones. A filter on **release titles** exists (`filterReleaseTitlesByRegEx`, applied to the title, or the tag if blank). The `version` is the **`tag_name`** by default; the release title can be used instead (`releaseTitleAsVersion`).

**Consequence.** Today a user filters `^eri-chat-` on one repository and always finds the APK, because every release has all six. With per-app tags, when `note-v1.1.9` is the newest release, the Chat entry meets a release without `eri-chat-*`: with fallback off it reports no release, with it on it finds `chat-v1.1.8`. **Mitigation:** on each of the six entries set *Filter release titles* (`^ERI Chat `), keep the APK regex and turn **fallback to older releases on**. Document the three settings in `apps/README.md`, the release notes and the store listing doc.

**Unverified.** (1) With the tag as version string, Obtainium compares `chat-v1.1.8` with the installed versionName `1.1.8` and may offer an update forever; the cure is title-as-version or a version-extraction setting, whose exact name and behaviour I did not verify. (2) Whether `smartname` sorting mixes the six tag families sensibly (the source falls back to date when names share no pattern). (3) Behaviour of the GitHub "Latest" flag (Obtainium uses `/latest` only with *verify latest tag*). **All three must be tried in Phase 0 on a throwaway public repository before the first real per-app tag.**

## 6. Server compatibility rule

Independent releases add a case: a server change rebuilds no client, so an unchanged app can face a contract it no longer understands, and a user who postpones an update lives with an old client for weeks.

**Recommendation: keep additive-only as the default rule (as §839/§842) and add a minimum-client mechanism for the exceptions.**
1. Clients send `X-ERI-App: <app>/<versionName>` on every HTTP request (one interceptor in `BrainHttp`) and keep `app_version` in `hello` (already there). iOS sends its marketing version.
2. The server reads it (UX only, never a security control) and has `ASSIST_MIN_CLIENT`, a JSON map such as `{"chat":"1.1.8"}`; an unknown app or a missing header is allowed.
3. **Soft by default:** `/v1/me` returns `client_update: {required, minimum, latest}` and the apps show a banner or blocking sheet. **Hard** (HTTP 426, code `client_too_old`) only for an endpoint whose old shape was removed, and only for that endpoint.
4. A SPEC section (`scripts/spec-new.py`) documents the header, the field and the rule: a breaking contract change bumps `ASSIST_MIN_CLIENT` for the apps that use it, after those apps have been released.

## 7. Migration: small ordered PRs (hours are rough)

| # | PR | h |
|---|---|---|
| 0 | Phase 0, no repo change: Obtainium test on a throwaway repository; seed `<app>-v1.1.7` tags; add the ruleset patterns | 3 |
| 1 | `android-affected.py`, catalog `inputs`, tests, graph verifier; not wired yet | 8 |
| 2 | PR and `main` steps use the script (`_android-app.yml`, `pr.yml` flag); remove the hand `paths` | 4 |
| 3 | Per-app release workflow (`plan`, per-app tag, release and assets; dispatch only) plus docs (`android.md`, `apps/README.md`) | 10 |
| 4 | Server: `X-ERI-App` interceptor, `ASSIST_MIN_CLIENT`, `/v1/me.client_update`, SPEC section, banner in the apps | 8 |
| 5 | iOS wrapper: affected check, `ERI_MARKETING_VERSION` from the app's tag, `ERI_UPLOAD_OK=1` still required | 3 |

About 35 h. Old `v*` releases stay untouched. Rollback: keep the `v*` trigger of `android-release.yml` until PR 3 has run cleanly twice.

## 8. Risks

- A missed dependency gives a silently stale app (section 2); mitigated by the verifier and the build-all fallbacks.
- Obtainium settings are per user: every existing entry must be edited once; an unedited entry stops updating without an error.
- Two parallel releases of the same app: use a `concurrency` group per app.
- Unchanged apps drift from the server over time; the minimum-client mechanism is what limits it.
- A signing or R8 problem found only at release time: unchanged from today.

## 9. Decisions for the owner

1. **Tag naming `<app>-vX.Y.Z` and one version per app** (not a shared train). Recommend yes.
2. **Detection by the static module graph with build-all fallback**, replacing the path lists. Recommend yes.
3. **Trigger:** dispatch-only at first, automatic on merge after two clean runs. Recommend this.
4. **Keep `v*` tags for the server stack** (images, arm64, privacy) and leave Android on its own prefixes. Recommend yes: images already get `sha-<main>` and `latest`.
5. **Minimum client:** soft banner by default, 426 only for breaking endpoints. Recommend yes, with no scheduled "build all" release unless a signing or dependency update requires it.
