// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.store

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** The notes store on the iOS system SQLite: create, query, FTS (the exact flavour Android uses), transactions, migrations. */
class NotesStoreIosTest {
    private fun note(id: String, title: String, body: String = "", category: String = "", modified: Long = 100, remote: Long? = null) =
        NoteRow(localId = id, remoteId = remote, title = title, body = body, category = category, modified = modified)

    private fun store(path: String = freshDbPath("notes.db")) = NotesDb(openIosSqlDb(path, NotesSchema))

    private fun NotesDb.titles(text: String) = list(text = text).map { it.title }

    @Test fun createsTheFileAndTheFolderAndStoresTheVersion() {
        val path = freshDbPath("notes.db")
        val db = openIosSqlDb(path, NotesSchema)
        assertTrue(fileExists(path))
        assertEquals(2, db.query("PRAGMA user_version") { it.int("user_version") }.single())
        assertEquals("wal", db.query("PRAGMA journal_mode") { it.string("journal_mode") }.single())
        db.close()
    }

    @Test fun insertGetUpdatePurgeRoundTripEveryField() {
        val s = store()
        val n = NoteRow(
            localId = "a", remoteId = 7, etag = "e1", title = "Titolo", body = "Corpo", category = "A/B", favorite = true,
            modified = 1234, readonly = true, dirty = true, deleted = false, conflict = true, rev = 9,
            syncedHash = "h0", sentHashes = listOf("h1", "h2"),
        )
        s.insert(n)
        assertEquals(n, s.get("a"))
        assertEquals(n, s.byRemoteId(7))
        assertNull(s.byRemoteId(8))
        val changed = s.update("a") { it.copy(title = "Nuovo", etag = null, syncedHash = null, sentHashes = emptyList()) }
        assertEquals("Nuovo", changed?.title)
        assertEquals(n.copy(title = "Nuovo", etag = null, syncedHash = null, sentHashes = emptyList()), s.get("a"))
        assertNull(s.update("missing") { it })
        s.purge("a")
        assertNull(s.get("a"))
    }

    @Test fun listOrderFoldersDirtyAndSynced() {
        val s = store()
        s.insert(note("1", "uno", category = "Casa", modified = 10, remote = 1))
        s.insert(note("2", "due", category = "Casa/Spesa", modified = 30).copy(dirty = true))
        s.insert(note("3", "tre", modified = 20).copy(favorite = true))
        s.insert(note("4", "quattro", category = "Casa", modified = 40).copy(deleted = true, dirty = true))
        assertEquals(listOf("due", "tre", "uno"), s.list().map { it.title })
        assertEquals(listOf("tre"), s.list(favoritesOnly = true).map { it.title })
        assertEquals(listOf("tre"), s.list(folder = "").map { it.title })
        assertEquals(listOf("due", "uno"), s.list(folder = "Casa").map { it.title })
        assertEquals(listOf("due"), s.list(folder = "Casa/Spesa").map { it.title })
        assertEquals(listOf("due", "quattro"), s.dirty().map { it.title })
        assertEquals(listOf("uno"), s.synced().map { it.title })
        assertEquals(listOf("Casa" to 1, "Casa/Spesa" to 1), s.categoryCounts().sortedBy { it.first })
    }

    @Test fun folderFilterEscapesLikeWildcards() {
        val s = store()
        s.insert(note("1", "x", category = "a_b/c"))
        s.insert(note("2", "y", category = "axb/c"))
        assertEquals(listOf("x"), s.list(folder = "a_b").map { it.title })
    }

    @Test fun metaSetReplaceDelete() {
        val s = store()
        assertNull(s.meta("k"))
        s.setMeta("k", "v1"); s.setMeta("k", "v2")
        assertEquals("v2", s.meta("k"))
        s.setMeta("k", null)
        assertNull(s.meta("k"))
    }

    // --- FTS: the same MATCH strings the app builds (NotesDb.ftsQuery), through the real list() ---

    @Test fun ftsFlavourIsFts4Unicode61WithDiacriticFolding() {
        val db = openIosSqlDb(freshDbPath("n.db"), NotesSchema)
        val sql = db.query("SELECT sql FROM sqlite_master WHERE name = 'notes_fts'") { it.string("sql") }.single()
        println("STORE-FTS os=" + platform.Foundation.NSProcessInfo.processInfo.operatingSystemVersionString + " model=" + (platform.Foundation.NSProcessInfo.processInfo.environment["SIMULATOR_MODEL_IDENTIFIER"] ?: "?") + " runtime=" + (platform.Foundation.NSProcessInfo.processInfo.environment["SIMULATOR_RUNTIME_VERSION"] ?: "?"))
        println("STORE-FTS sqlite_version=" + db.query("SELECT sqlite_version() AS v") { it.string("v") }.single())
        println("STORE-FTS notes_fts=$sql")
        val options = db.query("PRAGMA compile_options") { it.string("compile_options") }
        println("STORE-FTS compile_options=" + options.joinToString(","))
        assertTrue(sql.contains("fts4", ignoreCase = true), sql)
        assertTrue(sql.contains("unicode61"), "tokenizer fell back to the plain one: $sql")
        assertTrue(sql.contains("remove_diacritics=1"), sql)
        db.close()
    }

    @Test fun ftsWholeWordAccentCaseAndAnd() {
        val s = store()
        s.insert(note("1", "Viaggio a Lisbona", "pastéis de nata e tram 28"))
        s.insert(note("2", "Città di mare", "Lisbona è una città", modified = 50))
        s.insert(note("3", "Spesa", "latte uova pane", modified = 60))
        s.insert(note("4", "Giardino", "il tronco dell'albero", modified = 70))
        assertEquals(listOf("Viaggio a Lisbona", "Città di mare"), s.titles("lisbona"))   // newest first
        assertEquals(listOf("Città di mare"), s.titles("citta"))           // accent folding, query without accent
        assertEquals(listOf("Città di mare"), s.titles("CITTÀ"))           // case folding, query with accent
        assertEquals(listOf("Viaggio a Lisbona"), s.titles("pasteis nata")) // body, folding, AND of two words
        assertEquals(listOf("Viaggio a Lisbona"), s.titles("lisbona tram"))
        assertEquals(emptyList(), s.titles("lisbona latte"))               // AND: no note has both
        assertEquals(4, s.titles("   ").size)                              // nothing searchable = no filter
        assertEquals(listOf("Giardino"), s.titles("dell'albero"))         // the apostrophe splits the word, as the tokenizer does
    }

    /**
     * FINDING (SPEC §210): `"word"*` is NOT a prefix query in FTS3/4 — the `*` must be inside the
     * quotes (`"word*"`). `ftsQuery` builds the fixed form (the Android fix, #315); this pins the
     * difference against the real engine.
     */
    @Test fun ftsPrefixNeedsTheStarInsideTheQuotes() {
        val db = openIosSqlDb(freshDbPath("p.db"), NotesSchema)
        val s = NotesDb(db)
        s.insert(note("1", "Viaggio a Lisbona"))
        assertEquals(listOf("Viaggio a Lisbona"), s.titles("lisb"), "ftsQuery prefix-matches")
        fun hits(match: String) = db.query("SELECT docid FROM notes_fts WHERE notes_fts MATCH ?", listOf(match)) { it.long("docid") }
        assertEquals(1, hits("\"lisb*\"").size)
        assertEquals(1, hits("\"lisb*\" \"viag*\"").size)
        assertEquals(0, hits("\"lisb\"*").size)
        db.close()
    }

    @Test fun ftsFollowsUpdatesAndDeletesThroughTheTriggers() {
        val s = store()
        s.insert(note("1", "Vecchio titolo", "contenuto"))
        assertEquals(1, s.titles("vecchio").size)
        s.update("1") { it.copy(title = "Nuovo titolo") }
        assertEquals(0, s.titles("vecchio").size, "the old words must leave the index")
        assertEquals(1, s.titles("nuovo").size)
        s.update("1") { it.copy(deleted = true) }                        // tombstones are not listed
        assertEquals(0, s.titles("nuovo").size)
        s.update("1") { it.copy(deleted = false) }
        s.purge("1")
        assertEquals(0, s.titles("nuovo").size)
        assertEquals(0, s.titles("titolo").size)
    }

    // --- transactions ---

    @Test fun transactionRollsBackOnErrorAndKeepsGoing() {
        val db = openIosSqlDb(freshDbPath("t.db"), NotesSchema)
        db.execute("INSERT INTO meta (key, value) VALUES (?, ?)", "a", "1")
        assertFailsWith<IllegalStateException> {
            db.transaction {
                db.execute("INSERT INTO meta (key, value) VALUES (?, ?)", "b", "2")
                db.execute("DELETE FROM meta WHERE key = ?", "a")
                error("boom")
            }
        }
        assertEquals(listOf("a"), db.query("SELECT key FROM meta ORDER BY key") { it.string("key") })
        db.transaction {
            db.transaction { db.execute("INSERT INTO meta (key, value) VALUES (?, ?)", "c", "3") }  // nesting joins the outer one
            db.execute("INSERT INTO meta (key, value) VALUES (?, ?)", "d", null)
        }
        assertEquals(listOf("a", "c", "d"), db.query("SELECT key FROM meta ORDER BY key") { it.string("key") })
        assertTrue(db.query("SELECT value FROM meta WHERE key = 'd'") { it.isNull("value") }.single())
        db.close()
    }

    @Test fun aFailedInsideAConstraintRollsTheWholeTransactionBack() {
        val db = openIosSqlDb(freshDbPath("t2.db"), NotesSchema)
        assertFailsWith<Exception> {
            db.transaction {
                db.execute("INSERT INTO meta (key, value) VALUES (?, ?)", "x", "1")
                db.execute("INSERT INTO meta (key, value) VALUES (?, ?)", "x", "2")   // PRIMARY KEY violation
            }
        }
        assertEquals(0, db.query("SELECT key FROM meta") { it.string("key") }.size)
        db.close()
    }

    @Test fun reopeningKeepsTheData() {
        val path = freshDbPath("r.db")
        val a = NotesDb(openIosSqlDb(path, NotesSchema))
        a.insert(note("1", "Persistente"))
        a.close()
        val b = NotesDb(openIosSqlDb(path, NotesSchema))
        assertEquals("Persistente", b.get("1")?.title)
        assertEquals(listOf("Persistente"), b.titles("persistente"))
    }

    // --- migrations: databases written by the released app (frozen fixtures, see LegacyFixtures.kt) ---

    @Test fun opensTheCurrentReleaseDatabaseAndKeepsEveryRow() {
        val path = freshDbPath("v2.db")
        Legacy.notesV2(path) {
            exec("INSERT INTO notes (local_id, remote_id, etag, title, body, category, favorite, modified, readonly, dirty, deleted, conflict, rev, synced_hash, sent_hashes) VALUES ('n1', 11, 'et', 'Viaggio a Lisbona', 'pastéis', 'Viaggi', 1, 500, 0, 1, 0, 0, 3, 'sh', 'a b')")
            exec("INSERT INTO notes (local_id, title, body, modified) VALUES ('n2', 'Città', 'testo', 400)")
            exec("INSERT INTO notes (local_id, remote_id, title, body, modified, deleted, dirty) VALUES ('n3', 12, 'Cancellata', 'x', 300, 1, 1)")
            exec("INSERT INTO meta (key, value) VALUES ('sync_token', 'tok')")
        }
        val db = openIosSqlDb(path, NotesSchema)
        assertEquals(2, db.query("PRAGMA user_version") { it.int("user_version") }.single())
        val s = NotesDb(db)
        assertEquals(
            NoteRow("n1", 11, "et", "Viaggio a Lisbona", "pastéis", "Viaggi", true, 500, false, true, false, false, 3, "sh", listOf("a", "b")),
            s.get("n1"),
        )
        assertEquals(NoteRow("n2", null, null, "Città", "testo", "", false, 400), s.get("n2"))
        assertEquals(true, s.get("n3")?.deleted)
        assertEquals(3, db.query("SELECT COUNT(*) AS n FROM notes") { it.int("n") }.single())
        assertEquals("tok", s.meta("sync_token"))
        assertEquals(listOf("Viaggio a Lisbona"), s.titles("lisbona"))          // the FTS written by the old app still answers
        assertEquals(listOf("Città"), s.titles("citta"))
        assertEquals(listOf("n3"), s.dirty().filter { it.deleted }.map { it.localId })
        // and writes on top of it keep the index in step
        s.update("n2") { it.copy(title = "Paese") }
        assertEquals(emptyList(), s.titles("citta"))
        assertEquals(listOf("Paese"), s.titles("paese"))
        val sql = db.query("SELECT sql FROM sqlite_master WHERE name = 'notes_fts'") { it.string("sql") }.single()
        assertTrue(sql.contains("unicode61"), sql)
    }

    @Test fun upgradesAVersion1DatabaseWithoutLosingARow() {
        val path = freshDbPath("v1.db")
        Legacy.notesV1(path) {
            exec("INSERT INTO notes (local_id, remote_id, etag, title, body, category, favorite, modified, dirty, rev) VALUES ('old1', 5, 'e', 'Lisbona vecchia', 'corpo', 'Viaggi', 1, 900, 1, 2)")
            exec("INSERT INTO notes (local_id, title, body, modified) VALUES ('old2', 'Perché', 'testo', 800)")
            exec("INSERT INTO meta (key, value) VALUES ('k', 'v')")
        }
        val db = openIosSqlDb(path, NotesSchema)
        assertEquals(2, db.query("PRAGMA user_version") { it.int("user_version") }.single())
        val s = NotesDb(db)
        assertEquals(NoteRow("old1", 5, "e", "Lisbona vecchia", "corpo", "Viaggi", true, 900, false, true, false, false, 2, null, emptyList()), s.get("old1"))
        assertNotNull(s.get("old2"))
        assertEquals("v", s.meta("k"))
        assertEquals(listOf("Lisbona vecchia"), s.titles("lisbona"))
        assertEquals(listOf("Perché"), s.titles("perche"))
        // the new columns are writable and the old rows keep their FTS entries
        s.update("old1") { it.copy(syncedHash = "z", sentHashes = listOf("q")) }
        assertEquals("z", s.get("old1")?.syncedHash)
        assertEquals(listOf("Lisbona vecchia"), s.titles("lisbona"))
        // reopening a migrated file does not migrate again
        s.close()
        val again = NotesDb(openIosSqlDb(path, NotesSchema))
        assertEquals("z", again.get("old1")?.syncedHash)
    }

    @Test fun refusesADatabaseNewerThanTheCodeAndLeavesItAlone() {
        val path = freshDbPath("future.db")
        Legacy.notesV2(path) { exec("INSERT INTO notes (local_id, title, body, modified) VALUES ('f', 't', 'b', 1)") }
        rawConnection(path).also { it.setUserVersion(99) }.close()
        assertFailsWith<IllegalStateException> { openIosSqlDb(path, NotesSchema) }
        val c = rawConnection(path)
        c.prepare("PRAGMA user_version").use { it.step(); assertEquals(99, it.getLong(0).toInt()) }
        c.prepare("SELECT COUNT(*) FROM notes").use { it.step(); assertEquals(1, it.getLong(0).toInt()) }
        c.close()
    }
}
