## 520. ERI Brain for Android: strings in the shared Compose resources, one `BrainServices` port (2026-11-25, branch `refactor/brain-share-1`)

Step 1 of the `androidApp` code-sharing plan (`_plans/audit-androidapp-20261125.md`): the two things that stop any screen of `androidApp` from moving to `core/*` `commonMain`. No visible change on Android, no function removed, nothing changed for iOS.

### 520.1 Strings
- 507 keys used only by Compose calls (`stringResource` / `pluralStringResource`) move from `androidApp/src/main/res/values*/strings*.xml` to the Compose resources of the module that will own the screens: 35 to `:core:today` (keys used by `ui/today/`, files `today_strings*.xml`), 472 to `:core:brainshell` (`brain_strings*.xml`), English and Italian. 7 keys already shared with the same text in both languages lose their Android copy. Call sites: `R.string.x` becomes `Res.string.x` (`TodayRes.string.x` for the Today module), 32 Kotlin files.
- Stay in `res/`: keys read with `AppText.s`, `context.getString`, `@StringRes`, from the manifest or XML, or from tests, and 11 keys whose Android text differs from the shared one (`journal_voice`, `mem_confidence`, `mem_confirm`, `mem_delete*`, `mem_page`, `mem_to_review`, `mem_use_doc_*`, `today_refresh_failed`). Which wording wins is decided when their screen moves (Android's screens are the richer ones; iOS would change).
- `androidApp/tools/move_strings_to_shared.py` does it and can be re-run after a rebase (`--dry-run` prints the counts). `:core:today` and `:core:brainshell` now expose their `Res` class (`publicResClass = true`); `androidApp` depends on both.

### 520.2 `BrainServices`
- `:core:network` `commonMain`: `interface BrainServices { profiles, spaces, http, repository, sections, appScope }`. Android's `AppContainer` implements it and keeps everything that is only Android's (downloads, local model, offline voice, device agent, brain cache, app settings sync).
- `SectionViewModel`, `TodayViewModel`, `WorkViewModel`, `SpacesViewModel` and `Inbox` take `BrainServices` instead of `AppContainer`. `TodayViewModel` saves the forecast for the offline Assist through a hook (`onWeather`) instead of reaching `weatherCache`. `AppContainer.sections` is now a member (the cache-by-container extension is gone).
- This is the port the moved screens will use; iOS already builds the same objects in `MainViewController` (`BrainShellEnv`).

### 520.3 Checked
- `:androidApp:compileDebugKotlin`, `:androidApp:testDebugUnitTest`, `:androidApp:lintDebug`, `:core:{model,network,today,brainshell}:testDebugUnitTest`, `:core:{today,brainshell,network}:lintDebug`, in the `android-dev` container.
- `:androidApp:recordParityShots` on `origin/main` and on this branch (today, agenda, memories, more, notifications; light/dark, en/it = 20 PNG): 16 byte-identical; the 4 `notifications` differ only in the clock column (the fixture prints the time of the run: 14:05 vs 14:12, difference confined to x 515-557).

### 520.4 Not checked
- No emulator run: per-app language with Compose Resources (the app's own locale picker) was not seen on a device.
- iOS: `:core:today` / `:core:brainshell` now have a bigger resource bundle and a public `Res`; no Kotlin/Native compile here (`ios-build.yml` on CI, or the Mac).
