// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.tasks

import io.github.enricof64.eri.tasks.data.InMemoryTaskStore
import io.github.enricof64.eri.tasks.data.LocalList
import io.github.enricof64.eri.tasks.data.TaskFields
import io.github.enricof64.eri.tasks.domain.TaskOps
import kotlinx.coroutines.test.runTest
import kotlinx.datetime.LocalDate
import kotlinx.datetime.TimeZone
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

class TaskOpsTest {
    private val store = InMemoryTaskStore()
    private var ids = 0
    private var changes = 0
    // 2026-10-13T10:00:00Z
    private val clock = 1_791_885_600_000L
    private val ops = TaskOps(store, { clock }, { "id${++ids}" }, { TimeZone.UTC }) { changes++ }

    @Test fun addNeedsAListAndATitle() = runTest {
        assertNull(ops.addTitle("Niente liste"))
        store.setLists(listOf(LocalList("L1", "Inbox")))
        assertNull(ops.addTitle("   "))
        val t = ops.addTitle("  Comprare il pane ", due = "2026-10-14")!!
        assertEquals("Comprare il pane", t.fields.title)
        assertEquals("L1", t.listId)
        assertTrue(t.dirty)
        assertEquals(1, changes)
    }

    @Test fun editBumpsRevOnlyOnRealChange() = runTest {
        store.setLists(listOf(LocalList("L1", "Inbox")))
        val t = ops.addTitle("A")!!
        ops.edit(t.localId) { it }
        assertEquals(1, store.get(t.localId)!!.rev)
        ops.edit(t.localId) { it.copy(priority = 3) }
        assertEquals(2, store.get(t.localId)!!.rev)
    }

    @Test fun doneAndUndone() = runTest {
        store.setLists(listOf(LocalList("L1", "Inbox")))
        val t = ops.addTitle("A")!!
        ops.setDone(t.localId, true)
        val d = store.get(t.localId)!!.fields
        assertTrue(d.done)
        assertEquals("2026-10-13T10:00:00Z", d.completedAt)
        ops.setDone(t.localId, false)
        assertFalse(store.get(t.localId)!!.fields.done)
        assertNull(store.get(t.localId)!!.fields.completedAt)
    }

    @Test fun recurringTaskMovesToNextOccurrenceInsteadOfClosing() = runTest {
        store.setLists(listOf(LocalList("L1", "Inbox")))
        val t = ops.add(TaskFields("Bolletta", due = "2026-10-13", rrule = "FREQ=MONTHLY;COUNT=3"), "L1")
        ops.setDone(t.localId, true)
        val f = store.get(t.localId)!!.fields
        assertFalse(f.done)
        assertEquals("2026-11-13", f.due)
        assertEquals("FREQ=MONTHLY;COUNT=2", f.rrule)
    }

    @Test fun lastOccurrenceCloses() = runTest {
        store.setLists(listOf(LocalList("L1", "Inbox")))
        val t = ops.add(TaskFields("Una volta", due = "2026-10-13", rrule = "FREQ=DAILY;COUNT=1"), "L1")
        ops.setDone(t.localId, true)
        assertTrue(store.get(t.localId)!!.fields.done)
    }

    @Test fun dueDayKeepsTheTimeOfDay() = runTest {
        store.setLists(listOf(LocalList("L1", "Inbox")))
        val t = ops.add(TaskFields("Chiamare", due = "2026-10-13T18:00:00Z"), "L1")
        ops.setDueDay(t.localId, LocalDate(2026, 10, 20))
        assertEquals("2026-10-20T18:00:00Z", store.get(t.localId)!!.fields.due)
        ops.snooze(t.localId)
        assertEquals("2026-10-14T18:00:00Z", store.get(t.localId)!!.fields.due)
        ops.setDueDay(t.localId, null)
        assertNull(store.get(t.localId)!!.fields.due)
    }

    @Test fun deleteTakesTheSubtasksAndNeverSyncedOnesVanish() = runTest {
        store.setLists(listOf(LocalList("L1", "Inbox")))
        val p = ops.addTitle("Padre")!!
        ops.addTitle("Figlio", parentUid = p.uid)
        val synced = ops.addTitle("Sul server")!!
        store.update(synced.localId) { it.copy(remoteId = "r1") }
        ops.delete(p.localId)
        assertEquals(1, store.all().size, "never-synced parent and child are gone, not tombstones")
        ops.delete(synced.localId)
        assertTrue(store.get(synced.localId)!!.deleted)
        ops.restore(store.get(synced.localId)!!)
        assertFalse(store.get(synced.localId)!!.deleted)
    }

    @Test fun reorderSpacesPositions() = runTest {
        store.setLists(listOf(LocalList("L1", "Inbox")))
        val a = ops.addTitle("A")!!; val b = ops.addTitle("B")!!
        ops.reorder(listOf(b.localId, a.localId))
        assertEquals(1024L, store.get(b.localId)!!.fields.position)
        assertEquals(2048L, store.get(a.localId)!!.fields.position)
    }
}
