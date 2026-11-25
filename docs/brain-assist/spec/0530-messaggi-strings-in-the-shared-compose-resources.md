## 530. ERI Messaggi: its strings in the shared Compose resources, new module `:core:messaggi` (2026-11-25, branch `refactor/messaggi-share-1`)

Step 1 of the audit `audit-messaggi-phone-20261125` (ERI Messaggi), same method as ERI Chat's (§506). No visible change on Android; no function removed. Nothing in the ERI Messaggi code moved yet except where a string is read: the module only holds resources for now.

### 530.1 What moved
- New KMP + Compose Multiplatform module `:core:messaggi` (`settings.gradle.kts`, `core/messaggi/build.gradle.kts`; resource class `io.github.enricof64.eri.messaggi.resources.Res`, public). It is the home of the shared part of ERI Messaggi; the next steps (domain, Matrix client, view models, screens) land in the same module.
- 318 keys (plain strings and 4 plurals), English and Italian, from `app-messaggi/src/main/res/values{,-it}/strings.xml` to `core/messaggi/src/commonMain/composeResources/values{,-it}/messaggi_strings.xml`. 307 keys are only read by Compose calls and leave `res/`; 11 are also read by Android-only code (notification bodies and actions, a Toast, the view model, the voice-recording service) and are therefore in both places. Call sites: `stringResource(R.string.x)` becomes `stringResource(Res.string.x)` (`org.jetbrains.compose.resources`); the `when -> R.string.x` mappings of `RelinkScreen`, `SettingsScreen`, `LocalSmsSettings` and `ChatColorPreset.nameRes` now carry a `StringResource`.
- `app-messaggi/tools/move_strings_to_core_messaggi.py` does it, can be re-run after a rebase (moves what is movable now, rewrites the call sites) and only moves a key whose text is the same on screen: raw Android decoding against Compose's (`\n`, `\t` only), no non-positional `%`, no quotes, no `formatted`/`translatable` attributes.

### 530.2 What stays in `res/` on purpose
- Keys read with `context.getString` / `@StringRes` / a notification builder (`MessaggiNotifier`, `VoiceRecordingService`, `MainActivity`'s QR Toast, the SMS errors of `ConversationViewModel`), and `app_name` (a `resValue`).
- `forward_skipped_toast` («%d attachment(s)…»): a bare `%d` that Compose Resources does not fill. It is rewritten with a positional placeholder when `ConversationScreen` moves.
- 9 keys that nothing reads any more (`categories_open`, `transcribing_chip`, …) are left untouched: removing dead strings is not this refactor.
- The 11 shared-by-both keys: `SharedStringsInSyncTest` keeps the two copies equal (en, it). When the last Android-only reader of one goes (view models get a strings port, step 3), its `res/` copy goes too.

### 530.3 iOS
Nothing: no iOS app uses `:core:messaggi`, and one is not planned. The module has the iOS targets of `brain.kmp.library` (compiled only on macOS) and no `iosMain`.

### 530.4 Checked
- Every one of the 341 keys, en and it, shows the same text before and after: decoded from `origin/main`'s `strings.xml` and from the new `res/` or composeResources file, 718 comparisons, 0 differences.
- New reference screenshots for ERI Messaggi (`:app-messaggi:recordParityShots`, `MessaggiParityTest`): every `@Preview` of the module (found by name) plus Login, Settings (bridge connected / disconnected / unknown, ERI connected or not) and the chat colour cards, en + it (50 states, 100 images). Rendered on `origin/main` and on this branch: byte-identical.
- `:app-messaggi:testDebugUnitTest`, `:app-messaggi:lintDebug`, `:app-messaggi:assembleDebug`, `:core:messaggi:lintDebug`; `scripts/spec-sections.py`. CI: `core/messaggi` is excluded from the path filters of the other apps and added to ERI Messaggi tests and lint (`.github/android-apps.json`).

### 530.5 Not checked
- On a device: the Italian locale at run time (Compose Resources picks `values-it` from the system language like `res/` does; only the JVM is checked here), notifications, the voice-recording notification.
- `:core:messaggi` for iOS (only resources; nothing to compile).
