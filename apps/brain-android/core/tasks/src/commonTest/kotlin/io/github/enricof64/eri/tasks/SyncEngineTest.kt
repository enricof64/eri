// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.tasks

import io.github.enricof64.eri.tasks.data.InMemoryTaskStore
import io.github.enricof64.eri.tasks.data.TaskFields
import io.github.enricof64.eri.tasks.data.dirty
import io.github.enricof64.eri.tasks.data.visible
import io.github.enricof64.eri.tasks.domain.TaskOps
import io.github.enricof64.eri.tasks.sync.SyncEngine
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** Offline-first sync against a fake `/v1/tasks`: push, pull, conflicts, deletes, lost answers. */
class SyncEngineTest {
    private val server = FakeTasksServer()
    private val store = InMemoryTaskStore()
    private var clock = 1_000L
    private var ids = 0
    private val engine = SyncEngine(store, server, { clock++ }, { "id${++ids}" })
    private val actions = TaskOps(store, { clock++ }, { "id${++ids}" })

    private suspend fun local(title: String) = store.visible().first { it.fields.title == title }

    @Test fun pullsListsAndTasksThenNothingWhenUnchanged() = runTest {
        server.put("L2", "a.ics", TaskFields("Comprare vernice", labels = listOf("casa")))
        val r = engine.sync()
        assertFalse(r.offline)
        assertEquals(listOf("Inbox", "Casa"), store.lists().map { it.name })
        assertEquals("L1", store.meta(SyncEngine.META_DEFAULT_LIST))
        val t = local("Comprare vernice")
        assertEquals("L2", t.listId)
        assertEquals("ra.ics", t.ref)
        server.calls = 0
        engine.sync()
        assertEquals(1, server.calls, "ctags unchanged: one /sync call, no list re-read")
    }

    @Test fun offlineCreateThenPushWithPhoneUid() = runTest {
        engine.sync()
        server.offline = true
        val t = actions.addTitle("Pagare bolletta")!!
        assertTrue(engine.sync().offline)
        assertEquals(1, store.dirty().size, "still queued")
        server.offline = false
        engine.sync()
        val synced = store.get(t.localId)!!
        assertFalse(synced.dirty)
        assertEquals("${t.uid}.ics", synced.remoteId)
        assertEquals("L1", synced.remoteListId)
        assertNotNull(server.get("L1", "${t.uid}.ics"))
    }

    @Test fun aTaskTheServerRefusesKeepsItsErrorVisibleAndIsSentOncePerSync() = runTest {
        engine.sync()
        server.refuseTitle = "Troppo lunga"
        actions.addTitle("Troppo lunga")
        actions.addTitle("Normale")
        val r = engine.sync()
        assertEquals("tasks.invalid", r.error)
        assertEquals("tasks.invalid", store.meta(SyncEngine.META_LAST_ERROR), "the end of the sync must not erase it")
        assertEquals(1, server.refusedCreates, "not pushed a second time in the same sync")
        assertEquals(1, store.dirty().size, "the refused task stays queued locally")
        assertNotNull(server.get("L1", store.visible().first { it.fields.title == "Normale" }.remoteId!!), "the others still sync")
        server.refuseTitle = null
        assertNull(engine.sync().error)
        assertNull(store.meta(SyncEngine.META_LAST_ERROR))
    }

    @Test fun lostCreateAnswerIsNotDuplicated() = runTest {
        engine.sync()
        val t = actions.addTitle("Una volta sola")!!
        // the server got it, the answer never came back
        server.create("L1", t.uid, t.fields)
        engine.sync()
        assertEquals(1, server.tasks.values.count { it.title == "Una volta sola" })
        assertEquals(1, store.visible().count { it.fields.title == "Una volta sola" })
    }

    @Test fun subtaskMadeOfflinePointsAtParent() = runTest {
        engine.sync()
        val parent = actions.addTitle("Imbiancare", "L2")!!
        actions.addTitle("Scegliere colore", "L2", parentUid = parent.uid)
        engine.sync()
        val child = server.tasks.values.first { it.title == "Scegliere colore" }
        assertEquals(parent.uid, child.parentUid)
    }

    @Test fun conflictMergesFieldByField() = runTest {
        server.put("L1", "t.ics", TaskFields("Bolletta", due = "2026-10-16", labels = listOf("casa")))
        engine.sync()
        val t = local("Bolletta")
        actions.edit(t.localId) { it.copy(title = "Bolletta luce") }
        // meanwhile on another device
        server.update("L1", "t.ics", TaskFields("Bolletta", due = "2026-10-20", labels = listOf("casa", "urgente")),
            setOf("due", "labels"), null)
        engine.sync()
        val s = server.get("L1", "t.ics")!!
        assertEquals("Bolletta luce", s.title)
        assertEquals("2026-10-20", s.due)
        assertEquals(listOf("casa", "urgente"), s.labels)
        val l = local("Bolletta luce")
        assertFalse(l.dirty)
        assertEquals("2026-10-20", l.fields.due)
    }

    @Test fun completedElsewhereStaysCompleted() = runTest {
        server.put("L1", "t.ics", TaskFields("Chiamare Anna"))
        engine.sync()
        val t = local("Chiamare Anna")
        actions.edit(t.localId) { it.copy(notes = "numero nuovo") }
        server.update("L1", "t.ics", TaskFields("Chiamare Anna", done = true, completedAt = "2026-10-13T08:00:00Z"), setOf("done"), null)
        engine.sync()
        val s = server.get("L1", "t.ics")!!
        assertTrue(s.done)
        assertEquals("numero nuovo", s.notes)
    }

    @Test fun deleteMeetsAChangeElsewhereAndGivesWay() = runTest {
        server.put("L1", "t.ics", TaskFields("Rinnovare"))
        engine.sync()
        val t = local("Rinnovare")
        actions.delete(t.localId)
        server.update("L1", "t.ics", TaskFields("Rinnovare passaporto"), setOf("title"), null)
        engine.sync()
        assertNotNull(server.get("L1", "t.ics"))
        assertEquals("Rinnovare passaporto", local("Rinnovare passaporto").fields.title)
    }

    @Test fun deletedHere() = runTest {
        server.put("L1", "t.ics", TaskFields("Via"))
        engine.sync()
        actions.delete(local("Via").localId)
        engine.sync()
        assertNull(server.get("L1", "t.ics"))
        assertTrue(store.all().isEmpty())
    }

    @Test fun editedHereDeletedThereComesBack() = runTest {
        server.put("L1", "t.ics", TaskFields("Tenere"))
        engine.sync()
        val t = local("Tenere")
        actions.edit(t.localId) { it.copy(notes = "importante") }
        server.remove("L1", "t.ics")
        engine.sync()
        val back = server.tasks.values.single { it.title == "Tenere" }
        assertEquals("importante", back.notes)
        assertFalse(store.get(t.localId)!!.dirty)
    }

    @Test fun deletedElsewhereCleanIsRemoved() = runTest {
        server.put("L1", "t.ics", TaskFields("Sparito"))
        engine.sync()
        server.remove("L1", "t.ics")
        engine.sync()
        assertTrue(store.visible().none { it.fields.title == "Sparito" })
    }

    @Test fun moveBetweenLists() = runTest {
        server.put("L1", "t.ics", TaskFields("Spostami"))
        engine.sync()
        actions.move(local("Spostami").localId, "L2")
        engine.sync()
        assertNull(server.get("L1", "t.ics"))
        assertNotNull(server.get("L2", "t.ics"))
        assertEquals("L2", local("Spostami").remoteListId)
    }

    @Test fun listUnsharedTakesCleanTasksKeepsEdits() = runTest {
        server.put("L2", "a.ics", TaskFields("Pulito"))
        server.put("L2", "b.ics", TaskFields("Modificato"))
        engine.sync()
        actions.edit(local("Modificato").localId) { it.copy(notes = "mio") }
        server.lists.remove("L2")
        server.offline = true
        engine.sync()
        server.offline = false
        // pull first would push b to L2 which is gone: the server answers 404 → recreated in the default list
        engine.sync()
        assertTrue(store.visible().none { it.fields.title == "Pulito" })
        assertEquals("L1", local("Modificato").listId)
    }

    @Test fun recurringCompletionMovesTheDate() = runTest {
        engine.sync()
        val t = actions.add(TaskFields("Bolletta", due = "2026-10-16", rrule = "FREQ=MONTHLY"), "L1")
        actions.setDone(t.localId, true)
        val after = store.get(t.localId)!!
        assertFalse(after.fields.done)
        assertTrue(after.fields.due!! > "2026-10-16")
    }
}
