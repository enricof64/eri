## 521. ERI Chat for Android: 246 dead string keys removed (2026-11-25, branch `refactor/chat-clean-1`)

Final audit of chat / notes / tasks (25 November 2026), step 1: the string keys of `:app-chat` `res/values` that nothing reads any more. No visible change on Android; no function removed.

### 521.1 What was removed
- 246 keys, from `values/` and `values-it/` alike (492 elements). They are leftovers of SPEC 506-517: the move script copied each string into `composeResources` and did not remove the original when the text differed or the key went through `getString`.
- Four resource files were left with nothing in them and are deleted in both languages: `strings_redesign.xml`, `strings_studio.xml`, `strings_studio_catalog.xml`, `strings_trash.xml`. The group comments that no longer head any string went with them.

### 521.2 How a key was declared dead
A key counts as used when `R.string.x` / `R.plurals.x` appears anywhere under `apps/brain-android` (main, debug, test, testDebug, the other modules), or `@string/x` / `@plurals/x` in the manifest, `res/xml` or another values file. There is no `getIdentifier` in the app (grep), so a name built at run time is not a case. Android lint (`UnusedResources`) is the second opinion: it caught two keys (`back`, `mic_denied`) that the textual search had kept because `app-messaggi`, `app-notes` and `app-tasks` use the same names from their own `R`; they are removed too, and lint now reports no unused string of `:app-chat`.

### 521.3 Checked
- `:app-chat:compileDebugKotlin`, `:app-chat:testDebugUnitTest`, `:app-chat:lintDebug`; `:app-chat:recordParityShots` rendered on `origin/main` and on this branch: byte-identical; `scripts/spec-sections.py`.

### 521.4 Not checked
- Nothing was run on a device or emulator. A string read by name from outside the module (none found) would show only there.
