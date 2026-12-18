# ERI Note and ERI Task

Back to the [README](../README.md).

## ERI Note

Offline-first notes (SPEC §24). The notes live in the user's **Nextcloud Notes**
(the `Notes/` folder, already in the ERI RAG via eri-brain-ingest) **or, without Nextcloud, in ERI's own
notes store** (SPEC §243/§246, `notes_backend` internal/nextcloud); the app
talks only to `brain-assist` (`/v1/notes`), never to Nextcloud.

- **Local database = source of truth for the UI**: framework SQLite + FTS4
  (`data/SqliteNoteStore.kt`). No Room/SQLDelight: the repo had no persistence
  library, this is one table + an FTS index, and the sync logic only sees the
  `NoteStore` interface (JVM-tested with `InMemoryNoteStore`).
- **Autosave**: every keystroke is on screen at once and on disk 600 ms later
  (`dirty`, `rev`+1). Indicator: «Salvataggio…» → «Salvata · in attesa di sync»
  → «Sincronizzata».
- **Sync** (`sync/SyncEngine.kt`): push dirty notes (`POST`; `PUT` with
  `If-Match`), then pull incrementally (`prune_before` + `If-None-Match`, 304 =
  nothing). Triggers: an edit (2 s debounce), app foreground, network back (the
  shared `ServerReachability` rule of `core:network`), WorkManager (one-shot
  with a network constraint after an edit, plus hourly).
- **Never lose text**: 412 → the server version wins in place, the phone's text
  becomes «<title> (conflitto <date>)» with a badge, pushed too. Deleted offline
  = tombstone sent later, unless the note changed elsewhere (then it comes back).
  Edited here but deleted there = created again.
- UI (redesign v1, `core/designsystem`): list grouped by period with local
  search, folders (categories, «Nuova cartella») and favorites in the drawer;
  editor with a title field and a block body (paragraphs with light Markdown
  styling, real checklist rows, inline images — `ui/NoteDoc.kt`, pure and
  JVM-tested), a format pill (bold, bullet list, checkbox, image, dictation with
  the server's STT, online only) and the 44 dp orb: «Chiedi a ERI» reads the
  note and offers Riassumi / Crea task / Salva in memoria (`eri/NoteEri.kt`,
  SPEC §24.5); images stored next to the note on Nextcloud (SPEC §24.6);
  Markdown preview in the menu; share and share-in (`text/plain` → new note);
  two panes from 600 dp (unfolded foldable); Settings: Sincronizzazione, Tema,
  Dimensione testo, ERI (may it read notes). «Chiedi in ERI Chat» (menu) →
  `brain://chat` + `EXTRA_TEXT`: a new chat with the note in the composer,
  nothing sent for the user; ERI Chat missing → its GitHub releases (`https://github.com/enricof64/eri/releases?q=chat-v`, `ChatLink.DOWNLOAD_URL`).
- Debug build: `NotesGalleryActivity` draws every screen with mock data for
  emulator screenshots (`--es theme dark|light --es screen list|drawer|note|eri|eri-tasks|settings`).
- Settings via Gradle properties: `brain.notes.applicationId`
  (`io.github.enricof64.eri.notes`), `brain.notes.appName` (`ERI Note`),
  `brain.chat.applicationId` / `brain.chat.appName`, `brain.defaultServerUrl`,
  `brain.assistantName`.

## ERI Task

Offline-first tasks (SPEC §36, ADR `docs/adr/0001-eri-task-backbone.md`). The tasks live
in the person's own task store behind brain-assist's `TaskBackend` — **CalDAV VTODO on
their Nextcloud** (the same lists work in Tasks.org/DAVx5 and Apple Reminders) or, as an
optional integration, the person's own Vikunja; the app talks only to `/v1/tasks`.

- **Local database = source of truth for the UI** (`data/SqliteTaskStore.kt`, framework
  SQLite, one JSON row per task, in `no_backup/`); the logic sees `TaskStore`
  (JVM-tested with `InMemoryTaskStore`).
- **Sync** (`sync/SyncEngine.kt`): push (new → POST with the phone's UID, so a retried
  create is the same task and offline subtasks can point at it; moved → `move`; edited →
  PATCH of the changed fields with `If-Match`; deleted → DELETE with `If-Match`), then pull
  `/v1/tasks/sync?known=<list>:<ctag>` (only lists whose ctag moved come back). Triggers:
  an edit (1.5 s), app foreground and every 30 s while visible (tasks made by ERI's agents
  appear), network back, WorkManager (after an edit, and every 30 min).
- **Conflict rules** (`sync/TaskMerge.kt`): three-way merge per field against the last
  server version; completed wins; labels merge as sets; notes never lose text; otherwise
  the phone wins. A delete meeting a change elsewhere gives way; edited here but deleted
  there → created again.
- **Quick add in natural language** (`domain/QuickAddParser.kt`, Italian/English, offline):
  «pagare bolletta venerdì alle 18 #casa !alta ogni mese» → title, due, list, labels,
  priority, repeat, reminder; leftovers that look like a date go to `/v1/tasks/parse`
  (the server's model) when online.
- **Redesign v1** (handoff «ERI Task», `core/designsystem`: monochrome, Geist, EriOrb v2;
  `ui/TaskScreens.kt`, `TaskRows.kt`, `QuickAdd.kt`, `TaskSheet.kt`, `TaskKit.kt`): title +
  subtitle («Martedì 14 ottobre · 2 di 6 fatti» and the amber→lilac→aqua progress bar on
  Oggi), groups as cards with Mono overlines (IN RITARDO, OGGI, DOMANI…), rows with a round
  checkbox (rose border = high priority) and a Mono meta line (list dot, time, «ieri» / «N gg
  fa», sub-steps «1/3», «nuova»). List dots are data colours: a known name (Famiglia aqua,
  Lavoro/Task lilac, Personali amber, Promemoria neutral), else the list's own calendar
  colour folded onto the accents (`domain/ListAccent.kt`).
- Views: Inbox, Today (with overdue, and what was ticked off today struck through), Upcoming
  (by day + later), Overdue, Completed, each list (subtasks indented), labels, search. Swipe
  right = done, left = tomorrow; long-press a row and drag to reorder (X-APPLE-SORT-ORDER)
  or, in Upcoming, drop on another day (empty days appear while dragging). Recurring tasks
  move to their next date when completed (`domain/Recurrence.kt`, twin of the server's
  `recur.py`).
- **Detail sheet** (tap a task): checkbox + title, chips (date — rose when late —, time,
  list, priority, repeat, assignee), sub-steps (tick, add one), «Domani» (snooze, same
  time) and the full editor (pencil / «Modifica»: notes, reminders, labels, repeat, delete,
  «Chiedi a ERI»). On a wide screen the editor stays side by side.
- **Reminders** (`reminders/`): local alarms (exact when «Alarms & reminders» is allowed,
  else inexact), notification with «Fatto» / «Rimanda 1 h», rescheduled on boot and time
  changes; the notification permission is asked when the first reminder is set.
- Lists: show/hide (calendars that also hold events), new, rename, **share with another
  person of the install** (Nextcloud calendar sharing, read-only or editing).
- **«Chiedi a ERI»** on a task: plan it / break it into subtasks / schedule it → ERI Chat with
  a draft naming the task's ref («[a1b2c3]»), which ERI's `task_*` tools understand.
  **Voice**: the 44 dp orb of the quick-add bar is dictation — the phone's speech recogniser
  fills the line (the orb listens; the parse chips show what was understood); without a
  recogniser it opens ERI Brain's Assist pill (ERI's `task_add`), which a long press on
  the orb always does.
- **Quick-add bar** (sticky): live chips above the field (date, time, the target list with
  its dot, priority — `!` or «urgente» = high —, labels, repeat, reminder); the recognised
  words are already out of the title. In Spesa the same bar adds a product.
- **Spesa**: products by aisle (Mealie labels, list order; unlabelled under «Altro»),
  two-column tiles with a square checkbox — picked ones fade and are struck through in
  place —, «Svuota presi» (with confirmation), long press = delete / open the recipe.
- Screenshots: the debug build has `debug/TasksGalleryActivity` (fictional data, Italian,
  light/dark: `am start -n io.github.enricof64.eri.tasks.debug/io.github.enricof64.eri.tasks.debug.TasksGalleryActivity
  --es theme dark --es screen today|upcoming|inbox|list|spesa|sheet|drawer|quick|empty`).
- **Widget** «Oggi» (Glance): overdue + today, tick to complete, «+» for quick add.
- Icon: the family launcher icon (ERI orb + check), generated from `design/icons/`
- Settings via Gradle properties: `brain.tasks.applicationId` (`io.github.enricof64.eri.tasks`),
  `brain.tasks.appName` (`ERI Task`), `brain.chat.applicationId` / `brain.chat.appName`,
  `brain.defaultServerUrl`, `brain.assistantName`. CI: `android-apk.yml` (manuale: `android-tasks-apk.yml`), artifact
  `eri-task-debug`, file `eri-task-<ver>-debug.apk`; signed release APKs come from the
  `task-vX.Y.Z` GitHub releases (Obtainium filter `^eri-task-`, see `docs/guide/obtainium.md`).
- **Run** (2026-10-13): emulator Android 35 against a fake `/v1/tasks`: onboarding, Today
  with overdue, quick add «chiamare Anna domani alle 18 #casa !alta» (chips, POST to the
  right list), editor, completing a monthly task moved its due date on the server. Not
  recorded here: a run on a real phone (the apps were run on the emulator in this entry).
