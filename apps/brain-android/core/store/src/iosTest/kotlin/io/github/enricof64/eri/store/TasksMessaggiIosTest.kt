// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.store

import io.github.enricof64.eri.messaggi.data.MessaggiDatabase
import io.github.enricof64.eri.messaggi.data.StoredMessage
import io.github.enricof64.eri.messaggi.data.StoredRoom
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertNull
import kotlin.test.assertTrue

class TasksMessaggiIosTest {
    @Test fun tasksRoundTripAndMeta() {
        val path = freshDbPath("tasks.db")
        val s = TasksDb(openIosSqlDb(path, TasksSchema))
        s.put("a", """{"title":"Uno"}""")
        s.put("b", """{"title":"Due"}""")
        s.put("a", """{"title":"Uno","done":true}""")        // replaces, does not duplicate
        s.setMeta("k", "v")
        s.setMeta("lists", """[{"id":"L"}]""")
        s.delete("b")
        s.close()
        val again = TasksDb(openIosSqlDb(path, TasksSchema))
        assertEquals(listOf("""{"title":"Uno","done":true}"""), again.allJson())
        assertEquals("v", again.meta("k"))
        again.setMeta("k", null)
        assertNull(again.meta("k"))
        assertEquals("""[{"id":"L"}]""", again.meta("lists"))
    }

    @Test fun opensTheReleasedTasksDatabase() {
        val path = freshDbPath("tasks-v1.db")
        Legacy.tasksV1(path) {
            exec("INSERT INTO tasks (local_id, json) VALUES ('t1', '{\"title\":\"Comprare il pane\"}')")
            exec("INSERT INTO tasks (local_id, json) VALUES ('t2', 'not json')")
            exec("INSERT INTO meta (key, value) VALUES ('lists', '[1]')")
        }
        val db = openIosSqlDb(path, TasksSchema)
        assertEquals(1, db.query("PRAGMA user_version") { it.int("user_version") }.single())
        val s = TasksDb(db)
        assertEquals(setOf("""{"title":"Comprare il pane"}""", "not json"), s.allJson().toSet())   // every row comes back; decoding is the app's
        assertEquals("[1]", s.meta("lists"))
    }

    private fun room(id: String, vararg ts: Long) = StoredRoom("""{"id":"$id"}""", ts.map { StoredMessage("e$it", it, """{"t":$it}""") })

    @Test fun messaggiBatchRoundTripAndReplaceSemantics() {
        val path = freshDbPath("messaggi.db")
        val m = MessaggiDatabase(openIosSqlDb(path, MessaggiSchema))
        assertNull(m.readMetaUserId())
        m.writeBatch("@u:x", "s1", mapOf("!a" to room("a", 30, 10, 20), "!b" to room("b", 5)))
        m.writeBatch("@u:x", "s2", mapOf("!a" to room("a", 40, 50)))     // a full replacement of that room's messages
        m.writeBatch("@u:x", "s3", emptyMap())                           // a quiet long-poll still moves the token
        assertEquals("@u:x", m.readMetaUserId())
        assertEquals("s3", m.readMetaNextBatch())
        assertEquals(setOf("!a", "!b"), m.readRoomStateJsons().keys)
        assertEquals(listOf("""{"t":40}""", """{"t":50}"""), m.readMessageJsonsByRoom()["!a"])
        assertEquals(listOf("""{"t":5}"""), m.readMessageJsonsByRoom()["!b"])
        m.clear()
        assertNull(m.readMetaNextBatch())
        assertTrue(m.readRoomStateJsons().isEmpty() && m.readMessageJsonsByRoom().isEmpty())
    }

    @Test fun messaggiBatchIsAtomic() {
        val db = openIosSqlDb(freshDbPath("messaggi2.db"), MessaggiSchema)
        val m = MessaggiDatabase(db)
        m.writeBatch("@u:x", "s1", mapOf("!a" to room("a", 1)))
        // a duplicate event id inside one room is replaced (INSERT OR REPLACE), never an error; a broken room aborts everything
        db.execute("DROP TABLE message")
        assertFailsWith<Exception> { m.writeBatch("@u:x", "s2", mapOf("!a" to room("a", 2))) }
        assertEquals("s1", m.readMetaNextBatch(), "the resume token must not move when the batch failed")
    }

    @Test fun messaggiVersion5IsKeptAndOlderIsWiped() {
        val keep = freshDbPath("m5.db")
        Legacy.messaggi(keep, 5) {
            exec("INSERT INTO meta (key, value) VALUES ('user_id', '@e:x'), ('next_batch', 'tok')")
            exec("INSERT INTO room (room_id, state_json) VALUES ('!r', '{\"s\":1}')")
            exec("INSERT INTO message (room_id, event_id, ts, json) VALUES ('!r', '\$1', 10, '{\"m\":1}'), ('!r', '\$2', 5, '{\"m\":2}')")
        }
        val m = MessaggiDatabase(openIosSqlDb(keep, MessaggiSchema))
        assertEquals("@e:x", m.readMetaUserId())
        assertEquals("tok", m.readMetaNextBatch())
        assertEquals("""{"s":1}""", m.readRoomStateJsons()["!r"])
        assertEquals(listOf("""{"m":2}""", """{"m":1}"""), m.readMessageJsonsByRoom()["!r"])   // oldest first

        val wipe = freshDbPath("m4.db")
        Legacy.messaggi(wipe, 4) {
            exec("INSERT INTO meta (key, value) VALUES ('user_id', '@e:x'), ('next_batch', 'tok')")
            exec("INSERT INTO room (room_id, state_json) VALUES ('!r', '{}')")
        }
        val w = openIosSqlDb(wipe, MessaggiSchema)
        assertEquals(5, w.query("PRAGMA user_version") { it.int("user_version") }.single())
        val old = MessaggiDatabase(w)
        assertNull(old.readMetaNextBatch(), "an older cache is dropped: the next full sync rebuilds it")
        assertTrue(old.readRoomStateJsons().isEmpty())
        old.writeBatch("@e:x", "n", mapOf("!r" to room("r", 1)))                           // and the rebuilt tables work
        assertEquals("n", old.readMetaNextBatch())
    }
}
