## 506. ERI Chat strings live in the shared Compose resources (2026-11-25, branch `refactor/chat-strings-compose-resources`)

ERI Chat for Android read its texts from `app-chat/src/main/res` (`R.string`), the shared chat UI (`:core:chatui`, used by iOS) from `composeResources` (`Res.string`). A screen written with `R.string` cannot move to `commonMain`, so this is the first step of letting Android use the shared chat UI (audit 2026-11-25, step 3). It moves the strings, nothing else: no view model, no layout, no visible text changes.

### 506.1 Contract
- A key moves from `app-chat/src/main/res/values{,-it}/strings*.xml` to `core/chatui/src/commonMain/composeResources/values{,-it}/chat_strings*.xml` (same file stem, `chat_` prefix) only if **every** use is `stringResource(R.string.x ...)` / `pluralStringResource(R.plurals.x ...)`. The call sites become `stringResource(Res.string.x ...)` (Compose Resources' function, `import io.github.enricof64.eri.chatui.resources.*`). 799 keys moved.
- A key that already exists in `:core:chatui` with the **same text in both languages** is not copied: the Android copy is deleted and the call sites read the shared one. 73 keys.
- A key whose Android text **differs** from the shared one (18 keys: `export_markdown`, `offline_failed`, `settings_loading`, `focus_on/off`, `feedback_intro/pending`, `chat_ctx_*`, `second_opinion_header`, `artifacts_sub`, `trash_*`) is left alone: which wording wins is a product decision for the UI session, not for a refactor.
- Stays in `res/` (706 English keys): keys read with `context.getString`, `@StringRes`/`Int` flows (`when` returning `R.string.x`, `if (c) R.string.a else R.string.b`), from XML (`@string/`), the manifest, Android Auto, notifications, widgets, the share activity, and tests; `translatable="false"` / `formatted="false"` keys; the one `string-array`; any text with a `%` that is not `%N$s`/`%N$d`; texts wrapped in quotes.
- Text is carried over exactly as aapt shows it: the Compose Resources plugin does not unescape `\'`, does not collapse whitespace and (from memory of its source, not run) does not turn `%%` into `%`, so the moved texts are written already decoded (`'`, real `\n`).
- `app-chat/tools/move_strings_to_chatui.py` does the move and the rewrite and can be run again after a rebase (`--dry-run` prints the counts): it also moves what became movable and rewrites the `R.string.x` of keys that already live in `chat_*.xml`.

### 506.2 Tests and what is verified
- `FormatStringUsageTest` now also reads the shared XML and `Res.string.x`: a `%N$s` text shown without its argument still fails.
- Every moved key and every dropped duplicate (1744 key/language pairs) was decoded from the `.cvr` Compose Resources generates and compared with the original Android text decoded by aapt rules: 0 differences.
- Compiled in the `android-dev` container: `:app-chat:compileDebugKotlin`, `:app-chat:testDebugUnitTest`.

### 506.3 Not verified, on purpose left open
- No emulator run: Compose Resources' locale choice on Android (per-app language, §`AppLocales`) is trusted, not seen; iOS (`ios-build.yml`) is left to CI.
- Some shared texts (46 keys across `chatui`, `notes`, `tasks`, `brainshell`) contain `\'`. The Compose Resources plugin keeps the backslash in the generated `.cvr`; whether the runtime strips it was not checked (no iOS run), so it may show on iOS as a backslash before the apostrophe. A shared key with such a text is never treated as «identical» to an Android one (it would put the backslash on Android): those keys keep their Android copy. Worth checking on a simulator.
