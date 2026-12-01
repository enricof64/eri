// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.tasks

import io.github.enricof64.eri.tasks.screens.PlanPhase
import io.github.enricof64.eri.tasks.screens.PlanState
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.tasks.data.DayPlan
import io.github.enricof64.eri.tasks.data.InMemoryTaskStore
import io.github.enricof64.eri.tasks.data.LocalList
import io.github.enricof64.eri.tasks.data.LocalTask
import io.github.enricof64.eri.tasks.data.TaskFields
import io.github.enricof64.eri.tasks.domain.TaskOps
import io.github.enricof64.eri.tasks.sync.SyncEngine
import io.github.enricof64.eri.tasks.ui.TasksEvent
import io.github.enricof64.eri.tasks.ui.TasksViewModel
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.launch
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.UnconfinedTestDispatcher
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.setMain
import kotlinx.datetime.LocalDateTime
import kotlinx.datetime.TimeZone
import kotlinx.datetime.toInstant
import kotlin.test.AfterTest
import kotlin.test.BeforeTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** «Piano di oggi» and «Spezza in passi» on the phone (SPEC §44): fake server answers. */
@OptIn(ExperimentalCoroutinesApi::class)
class EriHelpsTest {
    private val dispatcher = StandardTestDispatcher()
    private val zone = TimeZone.of("Europe/Rome")
    private val nowMs = LocalDateTime(2026, 10, 13, 10, 0).toInstant(zone).toEpochMilliseconds()
    private val store = InMemoryTaskStore()
    private var ids = 0
    private val actions = TaskOps(store, { nowMs }, { "id${++ids}" }, { zone })

    @BeforeTest fun setUp() { Dispatchers.setMain(dispatcher) }
    @AfterTest fun tearDown() { Dispatchers.resetMain() }

    private suspend fun lists() {
        store.setLists(listOf(LocalList("L1", "Inbox")))
        store.setMeta(SyncEngine.META_DEFAULT_LIST, "L1")
    }

    @Test fun planIsKeptForTheDayAndCanBeHidden() = runTest(dispatcher) {
        lists()
        var calls = 0
        val vm = TasksViewModel(store, actions, { zone }, planner = { calls++; DayPlan(date = "2026-10-13", text = "Prima la bolletta.") })
        advanceUntilIdle()
        assertEquals(PlanPhase.IDLE, vm.ui.value.plan.phase)
        vm.makePlan()
        advanceUntilIdle()
        assertEquals(PlanPhase.DONE, vm.ui.value.plan.phase)
        assertEquals("Prima la bolletta.", vm.ui.value.plan.plan?.text)
        // a new screen (process restart) finds today's plan without asking again
        val again = TasksViewModel(store, actions, { zone }, planner = { calls++; DayPlan() })
        advanceUntilIdle()
        assertEquals("Prima la bolletta.", again.ui.value.plan.plan?.text)
        assertEquals(1, calls)
        again.hidePlan()
        advanceUntilIdle()
        assertTrue(again.ui.value.plan.hidden)
    }

    @Test fun planOfflineSaysSo() = runTest(dispatcher) {
        lists()
        val vm = TasksViewModel(store, actions, { zone }, planner = { throw BrainApiException(0, "network", "offline") })
        advanceUntilIdle()
        vm.makePlan()
        advanceUntilIdle()
        assertEquals(PlanPhase.ERROR, vm.ui.value.plan.phase)
        assertEquals("network", vm.ui.value.plan.error)
    }

    @Test fun splitWritesSubtasksInOrderSkippingExistingOnes() = runTest(dispatcher) {
        lists()
        val parent = actions.add(TaskFields("Rinnovare il passaporto"), "L1")
        actions.add(TaskFields("Trovare il vecchio passaporto", parentUid = parent.uid, position = 1024), "L1")
        var asked: LocalTask? = null
        val vm = TasksViewModel(store, actions, { zone }, splitter = { t ->
            asked = t; listOf("Trovare il vecchio passaporto", "Prenotare in questura", "Pagare il bollettino")
        })
        val events = mutableListOf<TasksEvent>()
        backgroundScope.launch(UnconfinedTestDispatcher(testScheduler)) { vm.events.collect { events += it } }
        advanceUntilIdle()
        vm.split(parent)
        advanceUntilIdle()
        assertEquals(parent.localId, asked?.localId)
        val subs = vm.subtasks(parent.uid)
        assertEquals(listOf("Trovare il vecchio passaporto", "Prenotare in questura", "Pagare il bollettino"), subs.map { it.fields.title })
        assertTrue(subs.all { it.listId == "L1" && it.dirty })
        assertEquals(TasksEvent.Split(2), events.last())
        assertNull(vm.ui.value.splitting)
    }

    @Test fun splitFailureIsReported() = runTest(dispatcher) {
        lists()
        val parent = actions.add(TaskFields("x"), "L1")
        val vm = TasksViewModel(store, actions, { zone }, splitter = { throw BrainApiException(502, "tasks.breakdown_failed", "no") })
        val events = mutableListOf<TasksEvent>()
        backgroundScope.launch(UnconfinedTestDispatcher(testScheduler)) { vm.events.collect { events += it } }
        advanceUntilIdle()
        vm.split(parent)
        advanceUntilIdle()
        assertEquals(TasksEvent.SplitFailed("tasks.breakdown_failed"), events.last())
        assertEquals(0, vm.subtasks(parent.uid).size)
    }
}
