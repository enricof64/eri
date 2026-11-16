## 210. iOS: the shared store — one SQLite layer for Notes, Tasks and Messaggi (2026-11-15, branch `feat/ios-storage`)

Goal: ERI Note, ERI Task and ERI Messaggi keep their data in SQLite; the iOS apps must open the **same** schema and run the
same SQL, and the Android apps, which are installed with real data, must keep opening the databases they already have.
New KMP module `apps/brain-android/core/store` (`:core:store`, `brain.kmp.library`: Android + `iosArm64` + `iosSimulatorArm64`).

- **Decision: keep the SQL, share it, do not rewrite it.** No SQLDelight/Room, no typed-query schema. The SQL strings, the file
  names, the indexes, the FTS4 table, the triggers and the `user_version` steps are the ones of the released code, moved
  verbatim into common code. A rewrite would have bought type safety at the price of a migration risk on every installed phone.
- **The abstraction is two small interfaces** (`SqlDb`: `execute`, `query`, `transaction`, `close`; `SqlRow`: columns by name)
  and `DbSchema` (`version`, `wal`, `create`, `upgrade`). `NotesSchema` (v2), `TasksSchema` (v1) and `MessaggiSchema` (v5) hold
  the released statements; changing the schema means a new version plus an `upgrade` step, never an edit of `create` alone.
- **Android implements `SqlDb` over the framework `SQLiteOpenHelper`** (`openAndroidSqlDb`), the very class that wrote the
  installed files: same engine (FTS4 included), same `onConfigure` (WAL for notes), same `onCreate`/`onUpgrade` bookkeeping
  (version 0 → create, lower → upgrade, both in one transaction that stores the version; a *newer* file throws on open and is
  left alone), same absolute path (`file.absolutePath` for Notes, `file.path` for Tasks, the bare name `messaggi.db` inside
  `databases/` for Messaggi). The apps call the same constructors as before. Locking is unchanged too: Notes and Messaggi reads bypass the write lock as before; Tasks reads (an in-memory cache) were always under it.
  Considered and rejected: androidx.sqlite's `AndroidSQLiteDriver` on Android. Its `open()` is a bare `openOrCreateDatabase`
  (no `onConfigure`, no version bookkeeping, a second implementation of what `SQLiteOpenHelper` already does) and a manual
  `BEGIN` on the framework's per-thread sessions can route a read to another connection. Keeping the helper makes Android
  unchanged **by construction**.
- **iOS implements it over the system SQLite** (`openIosSqlDb`) with androidx.sqlite's `NativeSQLiteDriver`
  (`androidx.sqlite:sqlite-framework` 2.7.1, Apache-2.0, iosMain only, listed in THIRD_PARTY_NOTICES; nothing new in the Android
  APKs). It reproduces the helper's logic (WAL, `user_version`, one transaction for create/upgrade, refusal of a newer file),
  creates the parent folder, and serialises calls with a recursive lock. Considered: a bundled SQLite (extra binary, a second
  engine to keep in step; parity comes from the tests, not from shipping the same binary: Android stays on the framework one)
  and our own cinterop (more code for nothing). The iOS binaries need `-lsqlite3`; `core/store/build.gradle.kts` sets it for
  every native binary of the module, and the iOS app project must do the same when it links the Kotlin framework.
- **Common vs platform.** Common (`commonMain`): `SqlDb`/`SqlRow`/`DbSchema`, the three schemas, `NotesDb` (every notes query,
  the FTS search string `ftsQuery`, row mapping, the read-modify-write `update` in a transaction, `NoteRow`), `TasksDb`, and
  `MessaggiDatabase` (moved as is, strings only). Android only: `openAndroidSqlDb`. iOS only: `openIosSqlDb`.
  **What did not move:** `LocalNote`, `LocalTask`, `NoteStore`/`TaskStore`, `InMemory*`, `SyncEngine` and `TaskMerge` stay in
  the app modules, as asked (the sync files are untouched). Moving only the models would not compile: Kotlin forbids a smart
  cast on a public property of another module, and `SyncEngine`, `TaskActions` and the UI rely on them (about twenty places).
  So `SqliteNoteStore` / `SqliteTaskStore` keep the `NoteStore`/`TaskStore` contract (suspend, write lock, `changes`) and map
  `LocalNote`↔`NoteRow`; the tasks JSON stays the app's. **Next step for the iOS Note/Task apps:** move the models, the store
  interfaces and the sync engine together into one KMP module (smart casts are fine inside a module) and wrap `NotesDb`/`TasksDb`
  the same way.
- **Tests.**
  - *Android migration test* (`core/store/src/androidUnitTest`, Robolectric 4.16.1 added as a **test-only** dependency; 13 JVM tests in the module, 9 of them on the framework SQLite, MIT, in
    THIRD_PARTY_NOTICES; `@Config(sdk = 34)`): `LegacyHelpers.kt` holds verbatim copies of the released `SQLiteOpenHelper`s
    (Notes v2, plus a v1 variant = the same `onCreate` before the hash columns; Tasks v1; Messaggi v5 and v4). Rows are written
    through them, the helpers are closed, the database is opened with the new code, and the test checks every field of every
    row, the FTS answers, `sent_hashes`, `user_version`, that a new install produces **the same `sqlite_master`** as the legacy
    code, that the **old helper still reads what the new code wrote** (rollback to an older APK), that a v4 Messaggi cache is
    wiped as before and a v5 one kept, and that a newer database is refused and left untouched. It also asserts `unicode61` in
    the legacy `notes_fts` SQL, so a silent fall-back to the plain tokenizer cannot pass.
  - *iOS tests* (`iosSimulatorArm64Test`, 23 tests): the same cases on the simulator, with fixtures written by a raw connection
    (frozen SQL, not by our schemas, so the test cannot agree with itself), plus create/insert/query, FTS (whole word, accent
    and case folding, AND, apostrophe, updates and deletes through the triggers), transaction rollback and nesting, reopening.
  - CI: `:core:store:testDebugUnitTest` and `:core:store:lintDebug` added to `.github/android-apps.json` for ERI Note, ERI Task
    and ERI Messaggi. The iOS tests run on the Mac only.
- **iOS FTS, measured on the simulator** (Xcode 26.6, iPhone simulator, iOS runtime 26.5 build 23F77, `iPhone18,1`):
  `sqlite_version()` = **3.51.0**; compile options include `ENABLE_FTS3`, `ENABLE_FTS3_PARENTHESIS`, `ENABLE_FTS3_TOKENIZER`,
  `ENABLE_FTS4`, `ENABLE_FTS5`, `THREADSAFE=2`. `CREATE VIRTUAL TABLE … USING fts4(content="notes", title, body,
  tokenize=unicode61 "remove_diacritics=1")` succeeds and `sqlite_master` keeps `unicode61` (no fallback): `citta` finds `città`,
  `CITTÀ` finds `città`, `pasteis` finds `pastéis`. **Not measured:** a physical iPhone's SQLite (the system library of its iOS
  version); `openIosSqlDb` would still fall back to the plain tokenizer if `unicode61` were missing, as Android does.
- **Finding, not changed here: the search string never did prefix matching.** `NotesDb.ftsQuery` (moved unchanged from
  `SqliteNoteStore.ftsQuery`) builds `"lisb"*`. In FTS3/4 the `*` of a prefix query goes **inside** the quotes (`"lisb*"`); outside,
  the term is matched as a whole word, so typing `lisb` does not find `Lisbona` (checked on SQLite 3.51 with the `sqlite3` CLI, on the iOS
  simulator and on the 3.32.2 SQLite of Robolectric's Android runtime; a phone's own SQLite was not checked, but the FTS3 parser is the same code). The comment above the function
  says "AND, prefix match", so this is a latent bug, not a design. It is left byte-identical on purpose (same behaviour on both
  platforms, `TextRulesTest` unchanged); `ftsPrefixNeedsTheStarInsideTheQuotes` (iOS and Android tests) pins the difference. The fix is one line
  (`"\"" + word + "*\""`) plus the expectations of `TextRulesTest`, and needs no migration (the index is unchanged).
- Not verified: the Android path on a real device or emulator (the migration test runs on Robolectric's SQLite, not on a phone's);
  the iOS path on a physical iPhone; concurrent use of one iOS database from several processes (App Group sharing).


