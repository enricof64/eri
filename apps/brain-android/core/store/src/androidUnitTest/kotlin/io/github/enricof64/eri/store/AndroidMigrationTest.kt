// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.store

import android.content.ContentValues
import android.database.sqlite.SQLiteDatabase
import android.database.sqlite.SQLiteOpenHelper
import io.github.enricof64.eri.messaggi.data.MessaggiDatabase
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.annotation.Config
import java.io.File
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue

/**
 * THE data-safety test of SPEC §210: databases written by the frozen released helpers
 * ([LegacyNotesHelper], [LegacyTasksHelper], [LegacyMessaggiHelper] — verbatim copies of the code
 * that is installed on phones) are closed, then opened with the new shared code on the framework
 * SQLite, and every row, FTS hit and `user_version` must survive.
 */
private fun <T> SQLiteOpenHelper.using(block: (SQLiteOpenHelper) -> T): T = try { block(this) } finally { close() }

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [34])
class AndroidMigrationTest {
    private val context get() = RuntimeEnvironment.getApplication()

    private fun tmp(name: String): File = File(context.cacheDir, "store-$name-${System.nanoTime()}/no_backup/$name").also { it.parentFile!!.mkdirs() }

    private fun userVersion(file: File): Int =
        SQLiteDatabase.openDatabase(file.absolutePath, null, SQLiteDatabase.OPEN_READONLY).use { it.version }

    private fun sqlOf(db: SqlDb, name: String) = db.query("SELECT sql FROM sqlite_master WHERE name = ?", listOf(name)) { it.string("sql") }.single()

    private fun notesValues(id: String, remote: Long?, title: String, body: String, category: String = "", modified: Long, version: Int = 2, dirty: Boolean = false, deleted: Boolean = false) =
        ContentValues().apply {
            put("local_id", id); if (remote != null) put("remote_id", remote) else putNull("remote_id")
            put("etag", "et-$id"); put("title", title); put("body", body); put("category", category)
            put("favorite", 1); put("modified", modified); put("readonly", 0); put("dirty", if (dirty) 1 else 0)
            put("deleted", if (deleted) 1 else 0); put("conflict", 0); put("rev", 4)
            if (version >= 2) { put("synced_hash", "sh-$id"); put("sent_hashes", "a b") }
        }

    private fun NotesDb.titles(text: String) = list(text = text).map { it.title }

    @Test fun notesV2OpensWithEveryRowAndTheFtsIndex() {
        val file = tmp("notes.db")
        LegacyNotesHelper(context, file, 2).using { h ->
            val db = h.writableDatabase
            assertTrue(sqlOfRaw(db, "notes_fts").contains("unicode61"), "the legacy fixture itself fell back to the plain tokenizer")
            db.insertOrThrow("notes", null, notesValues("n1", 11, "Viaggio a Lisbona", "pastéis", "Viaggi", 500, dirty = true))
            db.insertOrThrow("notes", null, notesValues("n2", null, "Città", "testo", "", 400))
            db.insertOrThrow("notes", null, notesValues("n3", 12, "Cancellata", "x", "", 300, deleted = true, dirty = true))
            db.insert("meta", null, ContentValues().apply { put("key", "sync_token"); put("value", "tok") })
        }
        assertEquals(2, userVersion(file))

        val sql = openAndroidSqlDb(context, file.absolutePath, NotesSchema)
        val s = NotesDb(sql)
        assertEquals(2, userVersion(file))
        assertEquals(
            NoteRow("n1", 11, "et-n1", "Viaggio a Lisbona", "pastéis", "Viaggi", true, 500, false, true, false, false, 4, "sh-n1", listOf("a", "b")),
            s.get("n1"),
        )
        assertEquals("Città", s.get("n2")?.title)
        assertEquals(true, s.get("n3")?.deleted)
        assertEquals(3, sql.query("SELECT COUNT(*) AS n FROM notes") { it.int("n") }.single())
        assertEquals("tok", s.meta("sync_token"))
        assertEquals(listOf("Viaggio a Lisbona"), s.titles("lisbona"))
        assertEquals(listOf("Città"), s.titles("citta"))
        assertTrue(sqlOf(sql, "notes_fts").contains("unicode61"))
        // the new code writes on top and keeps the index in step through the old triggers
        s.update("n2") { it.copy(title = "Paese") }
        assertEquals(emptyList(), s.titles("citta"))
        assertEquals(listOf("Paese"), s.titles("paese"))
        s.insert(NoteRow(localId = "n4", title = "Nuova", body = "x", modified = 1))
        assertEquals(listOf("Nuova"), s.titles("nuova"))
        s.close()
        // and the OLD code can still read what the new code wrote (rollback to an older APK)
        LegacyNotesHelper(context, file, 2).using { h ->
            h.readableDatabase.rawQuery("SELECT title FROM notes ORDER BY local_id", null).use { c ->
                val titles = buildList { while (c.moveToNext()) add(c.getString(0)) }
                assertEquals(listOf("Viaggio a Lisbona", "Paese", "Cancellata", "Nuova"), titles)
            }
        }
    }

    private fun sqlOfRaw(db: SQLiteDatabase, name: String) =
        db.rawQuery("SELECT sql FROM sqlite_master WHERE name = ?", arrayOf(name)).use { it.moveToFirst(); it.getString(0) }

    @Test fun conflictCountCountsOnlyVisibleConflictCopies() {
        val s = NotesDb(openAndroidSqlDb(context, tmp("notes.db").absolutePath, NotesSchema))
        s.insert(NoteRow(localId = "a", title = "a", body = "x", modified = 1, conflict = true))
        s.insert(NoteRow(localId = "b", title = "b", body = "x", modified = 1, conflict = true, deleted = true))
        s.insert(NoteRow(localId = "c", title = "c", body = "x", modified = 1))
        assertEquals(1, s.conflictCount())
        s.close()
    }

    @Test fun notesV1UpgradesWithoutLosingARow() {
        val file = tmp("notes.db")
        LegacyNotesHelper(context, file, 1).using { h ->
            val db = h.writableDatabase
            db.insertOrThrow("notes", null, notesValues("old1", 5, "Lisbona vecchia", "corpo", "Viaggi", 900, version = 1))
            db.insertOrThrow("notes", null, notesValues("old2", null, "Perché", "testo", "", 800, version = 1))
            db.insert("meta", null, ContentValues().apply { put("key", "k"); put("value", "v") })
        }
        assertEquals(1, userVersion(file))
        val sql = openAndroidSqlDb(context, file.absolutePath, NotesSchema)
        val s = NotesDb(sql)
        assertEquals(1, userVersion(file), "the helper opens lazily, as it always did")
        assertEquals(NoteRow("old1", 5, "et-old1", "Lisbona vecchia", "corpo", "Viaggi", true, 900, false, false, false, false, 4, null, emptyList()), s.get("old1"))
        assertEquals(2, userVersion(file))
        assertNotNull(s.get("old2"))
        assertEquals("v", s.meta("k"))
        assertEquals(listOf("Lisbona vecchia"), s.titles("lisbona"))
        assertEquals(listOf("Perché"), s.titles("perche"))
        s.update("old1") { it.copy(syncedHash = "z", sentHashes = listOf("q")) }
        assertEquals(listOf("z"), listOf(s.get("old1")?.syncedHash))
        assertEquals(listOf("Lisbona vecchia"), s.titles("lisbona"))
    }

    @Test fun aNewInstallGetsTheSameSchemaAsTheLegacyCode() {
        val legacy = tmp("legacy.db"); val fresh = tmp("fresh.db")
        LegacyNotesHelper(context, legacy, 2).using { it.writableDatabase }
        val db = openAndroidSqlDb(context, fresh.absolutePath, NotesSchema).also { NotesDb(it).get("none") }
        fun schema(path: File) = SQLiteDatabase.openDatabase(path.absolutePath, null, SQLiteDatabase.OPEN_READONLY).use { d ->
            d.rawQuery("SELECT type, name, tbl_name, sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' AND name NOT LIKE 'notes_fts_%' ORDER BY type, name", null).use { c ->
                buildList { while (c.moveToNext()) add(listOf(c.getString(0), c.getString(1), c.getString(2), c.getString(3))) }
            }
        }
        db.close()
        assertEquals(schema(legacy), schema(fresh))
        assertEquals(userVersion(legacy), userVersion(fresh))
        val mode = SQLiteDatabase.openDatabase(fresh.absolutePath, null, SQLiteDatabase.OPEN_READONLY).use { it.rawQuery("PRAGMA journal_mode", null).use { c -> c.moveToFirst(); c.getString(0) } }
        assertEquals("wal", mode)
    }

    /** Same finding as the iOS test of the same name (SPEC §210), on the framework SQLite Robolectric runs. */
    @Test fun ftsPrefixNeedsTheStarInsideTheQuotes() {
        val db = openAndroidSqlDb(context, tmp("p.db").absolutePath, NotesSchema)
        val notes = NotesDb(db)
        notes.insert(NoteRow(localId = "1", title = "Viaggio a Lisbona", body = "", modified = 1))
        println("STORE-FTS android sqlite_version=" + db.query("SELECT sqlite_version() AS v") { it.string("v") }.single())
        fun hits(match: String) = db.query("SELECT docid FROM notes_fts WHERE notes_fts MATCH ?", listOf(match)) { it.long("docid") }.size
        assertEquals(1, hits("\"lisbona\"*"))
        assertEquals(1, notes.titles("lisb").size, "ftsQuery prefix-matches")
        assertEquals(1, hits("\"lisb*\""))
        assertEquals(0, hits("\"lisb\"*"))
        db.close()
    }

    @Test fun tasksV1RoundTrip() {
        val file = tmp("tasks.db")
        val json = "{\"title\":\"Comprare il pane\"}"
        LegacyTasksHelper(context, file).using { h ->
            val db = h.writableDatabase
            db.insertWithOnConflict("tasks", null, ContentValues().apply { put("local_id", "t1"); put("json", json) }, SQLiteDatabase.CONFLICT_REPLACE)
            db.insertWithOnConflict("tasks", null, ContentValues().apply { put("local_id", "bad"); put("json", "not json") }, SQLiteDatabase.CONFLICT_REPLACE)
            db.insertWithOnConflict("meta", null, ContentValues().apply { put("key", "lists"); put("value", "[1]") }, SQLiteDatabase.CONFLICT_REPLACE)
        }
        val sql = openAndroidSqlDb(context, file.path, TasksSchema)
        val s = TasksDb(sql)
        assertEquals(1, userVersion(file))
        assertEquals(setOf(json, "not json"), s.allJson().toSet())
        assertEquals("[1]", s.meta("lists"))
        s.put("t1", "{\"title\":\"x\"}")
        s.close()
        assertEquals(setOf("{\"title\":\"x\"}", "not json"), TasksDb(openAndroidSqlDb(context, file.path, TasksSchema)).allJson().toSet())
    }

    private fun legacyMessaggi(version: Int, fill: Boolean) {
        LegacyMessaggiHelper(context, version).using { h ->
            val db = h.writableDatabase
            if (!fill) return@using
            db.insert("meta", null, ContentValues().apply { put("key", "user_id"); put("value", "@e:x") })
            db.insert("meta", null, ContentValues().apply { put("key", "next_batch"); put("value", "tok") })
            db.insert("room", null, ContentValues().apply { put("room_id", "!r"); put("state_json", "{\"s\":1}") })
            for ((id, ts) in listOf("\$1" to 10L, "\$2" to 5L)) {
                db.insert("message", null, ContentValues().apply { put("room_id", "!r"); put("event_id", id); put("ts", ts); put("json", "{\"m\":\"$id\"}") })
            }
        }
    }

    @Test fun messaggiVersion5IsKept() {
        legacyMessaggi(5, fill = true)
        val m = MessaggiDatabase(openAndroidSqlDb(context, "messaggi.db", MessaggiSchema))
        assertEquals("@e:x", m.readMetaUserId())
        assertEquals("tok", m.readMetaNextBatch())
        assertEquals("{\"s\":1}", m.readRoomStateJsons()["!r"])
        assertEquals(listOf("{\"m\":\"\$2\"}", "{\"m\":\"\$1\"}"), m.readMessageJsonsByRoom()["!r"])
        assertEquals(5, userVersion(context.getDatabasePath("messaggi.db")))
    }

    @Test fun messaggiOlderCacheIsWipedAsBefore() {
        legacyMessaggi(4, fill = true)
        val m = MessaggiDatabase(openAndroidSqlDb(context, "messaggi.db", MessaggiSchema))
        assertNull(m.readMetaNextBatch())
        assertTrue(m.readRoomStateJsons().isEmpty())
        assertEquals(5, userVersion(context.getDatabasePath("messaggi.db")))
        m.writeBatch("@e:x", "n", mapOf("!r" to io.github.enricof64.eri.messaggi.data.StoredRoom("{}", emptyList())))
        assertEquals("n", m.readMetaNextBatch())
    }

    @Test fun aNewerDatabaseIsRefusedAndLeftAlone() {
        legacyMessaggi(9, fill = true)
        assertFailsWith<Exception> { MessaggiDatabase(openAndroidSqlDb(context, "messaggi.db", MessaggiSchema)).readMetaUserId() }
        assertEquals(9, userVersion(context.getDatabasePath("messaggi.db")))
        LegacyMessaggiHelper(context, 9).using { h ->
            h.readableDatabase.rawQuery("SELECT COUNT(*) FROM message", null).use { c -> c.moveToFirst(); assertEquals(2, c.getInt(0)) }
        }
    }

    @Test fun transactionRollsBack() {
        val db = openAndroidSqlDb(context, tmp("t.db").absolutePath, TasksSchema)
        assertFailsWith<IllegalStateException> {
            db.transaction {
                db.execute("INSERT INTO meta (key, value) VALUES (?, ?)", "b", "2")
                error("boom")
            }
        }
        assertEquals(0, db.query("SELECT key FROM meta") { it.string("key") }.size)
        db.transaction { db.execute("INSERT INTO meta (key, value) VALUES (?, ?)", "c", null) }
        assertEquals(1, db.query("SELECT key FROM meta") { it.string("key") }.size)
        db.close()
    }
}
