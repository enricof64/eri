## 407. ERI Brain iOS: Memorie, open, fix, confirm, delete, add and the review queue (2026-11-18, branch `feat/ios-brain-memories`)

Row 2 of the gap table «Update 2026-11-18» in `docs/design/2026-11-16-ios-parity-brain.md`. Memorie on iOS was a read-only list with search; on Android (`MemoriesScreen.kt`)
the person opens a fact, corrects it, deletes it, adds one and works through «N to review» (SPEC §166: where a fact comes from, contradictions with documents, one-tap
confirm). This is the part of ERI the daily user trusts or stops trusting, so it is P1. **No server change**: every call already exists in `SectionsApi`
(`memory`, `updateMemory`, `confirmMemory`, `useDocument`, `memoryReview`, `deleteMemory`, `addMemory`).

### 407.1 Contract

- **Where.** Common Compose in `:core:brainshell`, package `brainshell.sections`: `MemoriesController.kt` (state, rules, the calls), `MemoriesScreen.kt` (list, detail, new memory).
  `SectionsBackend` gets seven calls with defaults (so existing fakes compile): `memoryReview`, `memory`, `addMemory`, `updateMemory`, `confirmMemory`, `useDocument`,
  `deleteMemory`. `SectionLoaders.memoryActions` is one controller per profile. The old read-only `MemoriesSection` in `SectionScreens.kt` is replaced.
- **List.** Search (400 ms debounce, as before), a «+» button (new memory), and an amber chip «N to review» when the queue is not empty (it toggles the list between the search and
  the queue, conflicts first, then newest). A row shows the text and «category · date · badge»; the dot is rose for a conflict, amber for «to confirm», grey otherwise.
- **A memory open.** Its text (large), «Edit» and «Delete», its category and tags, a Source card (from the document «…» p. N / from a chat, said by ERI or by you / said by you /
  imported / summarised by the Brain; the badge In conflict, Confirmed, To confirm; the confidence; the conflict sentence: the memory says X, the document says Y), «Use the document»
  (a conflict: asks first, then the server replaces the value) and «Confirm» (until confirmed), created and updated dates.
- **Edit.** Saves the person's own text with `confirm = true` (their words are stated and confirmed by definition, as Android's «Correggi»); Save is enabled only when the text is
  not blank and differs. The server's copy is read back; if that read fails the local text is shown (the change did go through).
- **New memory.** A page with a field: `MemoryAdd(text, infer = false)`, so ERI keeps exactly what was written (no extraction that rewrites it). No category or user picker on iOS
  (Android has them): the person's own memory, uncategorised.
- **Delete.** Behind a confirmation («ERI will forget it. This cannot be undone.»). The row leaves the list and the queue at once.
- **Sentences.** A toast after each change (saved, updated, confirmed, updated from the document, deleted). A failure is the **one short localised sentence by class** (offline, timeout,
  not authorised, server, other), never the exception text; buttons wait while a call runs. Texts are en and it resources (`mem_*`).
- **Keyboard.** The edit and new-memory pages are scrolling pages lifted by the keyboard inset (the shell consumes nothing while the keyboard is up).
- **Not done on purpose:** the user and category filters of Android's list, tags editing, opening the source document in a dialog (the document is in «Documenti»).
- **Debug seam:** `-eriDevMemory <id>` with `-eriDevFixture YES -eriDevTab memories` opens that fixture memory (`m1`..`m4`; `m4` has a conflict, `m2` is from a chat to confirm).

### 407.2 Tests and what is verified

JVM `MemoriesControllerTest` (7: the queue order, fixing replaces row and open memory, confirm leaves the queue, delete drops it everywhere and closes the memory, a failure is one kind and
keeps the row, add reloads, the badge and save rules). `compileKotlinIosSimulatorArm64` of `:core:brainshell` and `:app-ios-brain`.

### 407.3 Mac checklist (not done by the author)

(1) Memorie: the chip «2 to review» appears (fixture) and filters the list; (2) tap «The internet bill…»: the red conflict sentence, «Use the document» asks first and then the text becomes 34 euros;
(3) Edit, keyboard up: the field and Save stay visible, Save enables only after a change; (4) «+», write, Save: the new memory is first in the list and confirmed; (5) Delete asks, then the row disappears and the
queue count drops; (6) airplane mode then Delete: one short sentence, the memory stays; (7) dark theme and Italian.
