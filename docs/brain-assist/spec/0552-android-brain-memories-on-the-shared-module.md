## 552. ERI Brain for Android: Memorie moves to `:core:brainshell` (2026-11-25, branch `refactor/brain-memories-shared`)

Step 2 of the `androidApp` code-sharing plan (`_plans/audit-androidapp-20261125.md`), the Memorie block, after 520 (strings and the `BrainServices` port). Not «delete a duplicate»: the shared Memorie of iOS was the lighter one, so it grew to the superset first (Android's list with the people / category / tag chips, «what I know about X», the provenance card, the source document, a work space), Android's screen was replaced by it, and the Android copy went. No function removed on Android or iOS; the differences that are visible are listed in 552.4.

### 552.1 What moved
- `MemoriesScreen` (new, `:core:brainshell` `commonMain`): Android's list, row, detail, provenance card, document dialog and add dialog, verbatim except for the platform seams below. It replaces iOS's own `MemoriesSection`, which is gone.
- `MemoriesController` (rewritten): Android's `MemoriesViewModel` logic (query with debounce, `about` search, facets, review queue, selected memory, source document, `preview`) plus what iOS's controller had (busy flag, notice enum, 15 s UI timeout, the review queue leaves on confirm). It no longer reads a `Loader`: it owns the list state.
- `MemoriesBackend` (new port, `MemoriesBackend.kt`): search with user / category / tag, `about`, facets, review, one memory, add / update / confirm / use document / delete, the source file. `ApiMemoriesBackend` is the real one (a `SectionsApi` per call, optional work space; Android builds it over `BrainServices.sections.api(space)`, iOS gets it from `RepositorySectionsBackend.memoriesPort`); `SectionsMemoriesBackend` reads a plain `SectionsBackend` (the dev fixture and the fakes of the tests keep working, with no facets).
- `SectionsKit.kt` (new, internal): `ListDetail`, `DetailTopBar`, `ChipRow`, `EmptyHint`, `ConfirmDialog`, `Tag`, `MetaLine`, `ListBottomPadding`, copied from Android's `SectionsCommon`. `ListDetail` takes the back gesture from chatui's `PlatformBackHandler`.
- `memoryCategoryColor` and its test moved to `:core:brainshell` (`MemoriesControllerTest`); `twoDecimals` is new.
- `androidApp/ui/sections/MemoriesScreen.kt` goes from 517 to 58 lines (459 fewer in `androidApp/src/main/kotlin`, 32 Android string lines fewer):  `MemoriesViewModel` (holds the controller in `viewModelScope`, resets it when the profile changes, keeps `preview` / `select` for the design gallery and the parity shots), `MemoriesScreen(space)` (same signature, so the Brain shell and the Work shell are untouched) and `MetaLine` (still used by the Calls, Contacts and System screens, which have not moved).

### 552.2 Choices
- **Dates and scores come in through slots, not through a port of `ItFormat`.** The row prints «today», «3 days ago» through `dayLabel` (Android passes `ItFormat.relativeDay`) and a search score through `scoreLabel` (Android passes `"%.2f".format`, which follows the locale: `0,85` in Italian). Without a slot the screen uses the short date of the sections and `twoDecimals` (a point). `ItFormat` is `java.time` and owned by the Today block; porting it here as well would have made two copies. When Today moves, the slot can go.
- **`SectionsCommon` is left alone.** Every other Android section screen uses it. Its six helpers used here exist now in `SectionsKit.kt` too, as `internal` copies; they leave `androidApp` when the last screen that uses them moves.
- **The backend for iOS is one default member of `SectionsBackend`** (`memoriesPort`), kept inside the Memorie block of that interface so the other blocks that edit the file do not meet it.
- `imePadding` (iOS passes `true`): the edit fields lift above the keyboard as iOS's page did; Android's window already resizes.

### 552.3 The texts that differed (Android → shared, the one kept)
Android's wording is kept for the 11 keys; the shared (iOS) keys take it, so iOS reads like Android there. Italian in brackets.

| key | Android (kept) | shared before |
|---|---|---|
| `mem_to_review` | To review · 3 (Da rivedere · 3) | 3 to review (3 da rivedere) |
| `mem_confirm` | Confirm: it is right (Conferma: è giusto) | Confirm (Conferma) |
| `mem_delete` | Delete (Cancella) | Delete (Elimina) |
| `mem_delete_title` | Delete the memory? (Cancellare la memoria?) | Delete this memory? (Eliminare questa memoria?) |
| `mem_delete_body` | The Brain will forget it. A trace of the deletion stays in the history. | ERI will forget it. This cannot be undone. |
| `mem_confidence` | Reliability 82% (Affidabilità 82%) | Confidence 82% |
| `mem_use_doc_title` / `_body` | Use the document value? The memory says A, the document says B, … | Use the document? ERI will replace A with B … |
| `mem_msg_from_document` | Memory updated with the document value | Updated from the document |
| `mem_msg_deleted` (it) | Memoria cancellata | Memoria eliminata |
| `mem_page` | split: `mem_page` stays the « p. 3» suffix of a source line, the dialog's «Page 3» is the new `mem_page_n` | |
| `journal_voice`, `today_refresh_failed` | not Memorie: they stay for their screens | |

The conflict line lost its final full stop (Android's sentence had none); the Italian source / badge words are Android's lower-case ones (see 552.4 for English).

### 552.4 Differences, on purpose
1. **English Memorie no longer shows Italian.** The source line under every memory and in the detail («dal documento «x» p. 3», «fonte sconosciuta»), the badge («IN CONFLITTO») and the conflict sentence came from `MemoryProvenanceUi`, which is Italian only. The shared screen uses the localized strings iOS already had; Italian is word for word the same as before. Screenshots: `memories-*-en`, `memory-conflict-*-en`, `memory-chat-*-en`, before / after in the PR.
2. **Hard-coded Italian in the edit and add dialogs is localized**: the label «Testo» (`mem_text`) and the example of the new memory (`mem_new_example`).
3. **The list loading skeleton and the error page are the shared ones** (five grey lines; the title and sentence of the kind of failure: offline, timeout, access, server) instead of Android's avatar rows and the server's raw message. The toast of a failed change says the same sentence. Not in the screenshots (transient states).
4. **Buttons wait while a change runs** (`busy`, from iOS): Delete, Use the document, Confirm and Save are disabled until the call ends.
5. **Reviewing an empty queue says «Nothing to review»** instead of «No memory matches these filters».

### 552.5 iOS
- Memorie on iOS now draws the Android screen: the list with the title, count and search, the people chips when the profile has more than one (never before), category and tag chips when the server has facets (never before), «what I know about X» for a plain search, the source document, the add dialog with category and person. iOS's page-style «new memory» became the dialog. Nothing was removed that iOS could do: open, fix, confirm, delete, review queue, notices.
- `BrainShell` calls `MemoriesScreen(sections.memoryActions, imePadding = true)`; `SectionLoaders.memories` / `searchMemories` are gone (the controller owns the query). `devOpenMemory` still works.
- **To compile and look at on the Mac** (nothing here runs Kotlin/Native): `:core:brainshell` for iOS, the screen in the iOS simulator (wide layout on an iPad, the back gesture, the keyboard over the edit field, the dialogs), and `-eriDevTab memories` with the dev fixture.

### 552.6 Checked
- `:core:brainshell:testDebugUnitTest` (the controller test moved to the new controller, nine tests added: first load once, agents hidden, `about` versus filters, review as list, source document, new memory with category and person, reset, preview, colours and scores), `:androidApp:compileDebugKotlin`, `:androidApp:testDebugUnitTest`, `:androidApp:lintDebug`.
- `:androidApp:recordParityShots` on `origin/main` and on this branch: the five existing states (today, agenda, memories, more, notifications) and three new ones for what the plain list does not show (`memories-facets`: category / tag chips; `memory-conflict`: detail with document, page, reliability, conflict and «Use the document»; `memory-chat`: a chat fact to confirm), light / dark, en / it: results in the PR.
- `scripts/spec-sections.py`, `scripts/i18n-check.mjs` (0 hard problems; the Compose resources are not part of it).

### 552.7 Not checked
- Kotlin/Native: `:core:brainshell:compileCommonMainKotlinMetadata` cannot run on this host (it needs chatui's iOS metadata: `Unresolved reference 'preferredLanguages'`); I reviewed `commonMain` for JVM-only calls by hand (none: no `String.format`, `java.*`, `LocalContext`).
- No emulator: the Work shell's Memorie (a space), the add dialog, the document dialog, a real server.
