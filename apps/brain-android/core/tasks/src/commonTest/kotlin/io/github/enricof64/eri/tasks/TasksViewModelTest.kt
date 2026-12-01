// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.tasks

import io.github.enricof64.eri.tasks.data.InMemoryTaskStore
import io.github.enricof64.eri.tasks.data.LocalList
import io.github.enricof64.eri.tasks.data.ParsedRemote
import io.github.enricof64.eri.tasks.data.TaskFields
import io.github.enricof64.eri.tasks.data.visible
import io.github.enricof64.eri.tasks.domain.BoardRow
import io.github.enricof64.eri.tasks.domain.TaskOps
import io.github.enricof64.eri.tasks.domain.BoardView
import io.github.enricof64.eri.tasks.sync.SyncEngine
import io.github.enricof64.eri.tasks.ui.TasksEvent
import io.github.enricof64.eri.tasks.ui.TasksViewModel
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.launch
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.setMain
import kotlinx.datetime.LocalDate
import kotlinx.datetime.LocalDateTime
import kotlinx.datetime.TimeZone
import kotlinx.datetime.toInstant
import kotlin.test.AfterTest
import kotlin.test.BeforeTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

@OptIn(ExperimentalCoroutinesApi::class)
class TasksViewModelTest {
    private val dispatcher = StandardTestDispatcher()
    private val zone = TimeZone.of("Europe/Rome")
    // Tuesday 13 October 2026, 10:00
    private val nowMs = LocalDateTime(2026, 10, 13, 10, 0).toInstant(zone).toEpochMilliseconds()
    private val store = InMemoryTaskStore()
    private var ids = 0
    private var localChanges = 0
    private val actions = TaskOps(store, { nowMs }, { "id${++ids}" }, { zone }) { localChanges++ }

    @BeforeTest fun setUp() { Dispatchers.setMain(dispatcher) }
    @AfterTest fun tearDown() { Dispatchers.resetMain() }

    private suspend fun lists() {
        store.setLists(listOf(LocalList("L1", "Inbox"), LocalList("L2", "Casa"), LocalList("L3", "Calendario Google")))
        store.setMeta(SyncEngine.META_DEFAULT_LIST, "L1")
    }

    private fun vm(serverParse: (suspend (String, List<String>, List<String>) -> ParsedRemote?)? = null) =
        TasksViewModel(store, actions, { zone }, serverParse)

    @Test fun quickAddParsesAndGoesToTheNamedList() = runTest(dispatcher) {
        lists()
        val vm = vm()
        advanceUntilIdle()
        vm.onQuickText("pagare bolletta venerdì alle 18 #casa !alta ogni mese")
        assertEquals("Casa", vm.ui.value.quick?.listName)
        vm.submitQuick()
        advanceUntilIdle()
        val t = store.visible().single()
        assertEquals("L2", t.listId)
        assertEquals("Pagare bolletta", t.fields.title)
        assertEquals("2026-10-16T18:00:00+02:00", t.fields.due)
        assertEquals(3, t.fields.priority)
        assertEquals("FREQ=MONTHLY", t.fields.rrule)
        assertEquals(0, t.fields.reminders.single().beforeMin)
        assertTrue(t.dirty)
        assertEquals("", vm.ui.value.quickText)
        assertTrue(localChanges > 0)
    }

    @Test fun todayViewDefaultsToToday() = runTest(dispatcher) {
        lists()
        val vm = vm()
        advanceUntilIdle()
        vm.onQuickText("comprare il pane")
        vm.submitQuick()
        advanceUntilIdle()
        assertEquals("2026-10-13", store.visible().single().fields.due)
        val rows = vm.ui.value.rows
        assertTrue(rows.first() is BoardRow.Header && rows.any { it is BoardRow.Item })
    }

    @Test fun serverFallbackOnlyWhenUncertain() = runTest(dispatcher) {
        lists()
        var asked = 0
        val vm = vm { _, _, _ -> asked++; ParsedRemote(title = "Riunione", due = "2026-11-10", list = "Casa") }
        advanceUntilIdle()
        vm.show(BoardView.Inbox)
        vm.onQuickText("riunione il secondo martedì del mese prossimo")
        vm.submitQuick()
        vm.onQuickText("comprare il pane")
        vm.submitQuick()
        advanceUntilIdle()
        assertEquals(1, asked)
        val r = store.visible().first { it.fields.title == "Riunione" }
        assertEquals("2026-11-10", r.fields.due)
        assertEquals("L2", r.listId)
    }

    @Test fun overdueTodayUpcomingAndHiddenLists() = runTest(dispatcher) {
        lists()
        actions.add(TaskFields("Scaduto", due = "2026-10-10"), "L1")
        actions.add(TaskFields("Oggi", due = "2026-10-13T18:00:00+02:00"), "L2")
        actions.add(TaskFields("Domani", due = "2026-10-14"), "L1")
        actions.add(TaskFields("Evento importato", due = "2026-10-13"), "L3")
        val vm = vm()
        advanceUntilIdle()
        vm.setHidden("L3", true)
        advanceUntilIdle()
        val today = vm.ui.value.rows.filterIsInstance<BoardRow.Item>().map { it.task.fields.title }
        assertEquals(listOf("Scaduto", "Oggi"), today)
        assertEquals(2, vm.ui.value.counts["today"])
        vm.show(BoardView.Upcoming)
        advanceUntilIdle()
        val up = vm.ui.value.rows
        val idx = up.indexOfFirst { it is BoardRow.Item && it.task.fields.title == "Domani" }
        assertEquals(LocalDate(2026, 10, 14), (up[idx - 1] as BoardRow.Header).day)
    }

    @Test fun completeSnoozeDeleteUndo() = runTest(dispatcher) {
        lists()
        val t = actions.add(TaskFields("Chiamare", due = "2026-10-13T18:00:00+02:00"), "L1")
        val vm = vm()
        advanceUntilIdle()
        vm.snooze(t)
        advanceUntilIdle()
        assertEquals("2026-10-14T18:00:00+02:00", store.get(t.localId)!!.fields.due, "tomorrow, same time")
        vm.toggleDone(store.get(t.localId)!!)
        advanceUntilIdle()
        assertTrue(store.get(t.localId)!!.fields.done)
        val events = mutableListOf<TasksEvent>()
        val job = backgroundScope.launch { vm.events.collect { events += it } }
        advanceUntilIdle()
        vm.delete(store.get(t.localId)!!)
        advanceUntilIdle()
        assertTrue(store.visible().isEmpty(), "never synced: gone at once")
        val deleted = events.filterIsInstance<TasksEvent.Deleted>().single()
        vm.undoDelete(deleted.task)
        advanceUntilIdle()
        assertEquals(1, store.visible().size)
        job.cancel()
    }

    @Test fun undoChangesSaysDoneAndSnoozedAndPutsTheTaskBack() = runTest(dispatcher) {
        lists()
        val t = actions.add(TaskFields("Chiamare", due = "2026-10-13T18:00:00+02:00"), "L1")
        val plain = vm()
        val iosLike = TasksViewModel(store, actions, { zone }, undoChanges = true)
        val plainEvents = mutableListOf<TasksEvent>()
        val events = mutableListOf<TasksEvent>()
        backgroundScope.launch { plain.events.collect { plainEvents += it } }
        backgroundScope.launch { iosLike.events.collect { events += it } }
        advanceUntilIdle()
        plain.toggleDone(t)
        advanceUntilIdle()
        assertTrue(plainEvents.isEmpty(), "the Android tick stays silent")
        plain.toggleDone(store.get(t.localId)!!)
        advanceUntilIdle()
        iosLike.snooze(store.get(t.localId)!!)
        advanceUntilIdle()
        val changed = events.filterIsInstance<TasksEvent.Changed>().single()
        assertTrue(changed.snoozed)
        assertEquals("2026-10-14T18:00:00+02:00", store.get(t.localId)!!.fields.due)
        iosLike.undoChange(changed.before)
        advanceUntilIdle()
        assertEquals("2026-10-13T18:00:00+02:00", store.get(t.localId)!!.fields.due, "Undo puts the day back")
    }

    @Test fun dragReordersSiblingsAndReschedulesInUpcoming() = runTest(dispatcher) {
        lists()
        val a = actions.add(TaskFields("A"), "L2")
        val b = actions.add(TaskFields("B"), "L2")
        val c = actions.add(TaskFields("C", due = "2026-10-15"), "L2")
        val vm = vm()
        advanceUntilIdle()
        vm.show(BoardView.InList("L2"))
        advanceUntilIdle()
        val rows = vm.ui.value.rows.toMutableList()
        assertEquals(listOf("C", "A", "B"), rows.filterIsInstance<BoardRow.Item>().map { it.task.fields.title }, "due first")
        val moved = rows.removeAt(rows.indexOfFirst { it is BoardRow.Item && it.task.localId == a.localId })
        rows.add(moved)
        vm.dropped(a, rows)
        advanceUntilIdle()
        assertEquals(listOf("C", "B", "A"), vm.ui.value.rows.filterIsInstance<BoardRow.Item>().map { it.task.fields.title })

        vm.show(BoardView.Upcoming)
        advanceUntilIdle()
        val up = vm.ui.value.rows.toMutableList()
        val item = up.removeAt(up.indexOfFirst { it is BoardRow.Item && it.task.localId == c.localId })
        val target = up.indexOfFirst { it is BoardRow.Header && it.day == LocalDate(2026, 10, 20) }
        up.add(target + 1, item)
        vm.dropped(store.get(c.localId)!!, up)
        advanceUntilIdle()
        assertEquals("2026-10-20", store.get(c.localId)!!.fields.due)
        assertFalse(store.get(a.localId)!!.fields.done || store.get(b.localId)!!.fields.done)
    }

    @Test fun subtasksAreIndentedUnderTheirParent() = runTest(dispatcher) {
        lists()
        val p = actions.add(TaskFields("Imbiancare"), "L2")
        actions.add(TaskFields("Scegliere colore", parentUid = p.uid), "L2")
        actions.add(TaskFields("Comprare rulli", parentUid = p.uid, done = true), "L2")
        val vm = vm()
        advanceUntilIdle()
        vm.show(BoardView.InList("L2"))
        advanceUntilIdle()
        val items = vm.ui.value.rows.filterIsInstance<BoardRow.Item>()
        assertEquals(listOf("Imbiancare" to 0, "Scegliere colore" to 1), items.map { it.task.fields.title to it.depth })
        assertEquals(2, items[0].childCount)
        assertEquals(1, items[0].childDone)
    }

    @Test fun searchIgnoresAccentsAndCase() = runTest(dispatcher) {
        lists()
        actions.add(TaskFields("Città: rinnovare carta d'identità", labels = listOf("Comune")), "L1")
        val vm = vm()
        advanceUntilIdle()
        vm.show(BoardView.Search("citta COMUNE"))
        advanceUntilIdle()
        assertEquals(1, vm.ui.value.rows.size)
    }
}
