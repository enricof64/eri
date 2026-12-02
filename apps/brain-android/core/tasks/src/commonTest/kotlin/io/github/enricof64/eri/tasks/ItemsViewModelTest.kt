// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.tasks

import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.tasks.data.InMemoryTaskStore
import io.github.enricof64.eri.tasks.data.ItemProject
import io.github.enricof64.eri.tasks.data.ItemStatus
import io.github.enricof64.eri.tasks.data.ItemsCache
import io.github.enricof64.eri.tasks.data.ItemsResponse
import io.github.enricof64.eri.tasks.data.LocalList
import io.github.enricof64.eri.tasks.data.PartialSpace
import io.github.enricof64.eri.tasks.data.ProjectCaps
import io.github.enricof64.eri.tasks.data.ProjectChoice
import io.github.enricof64.eri.tasks.data.ProjectChoices
import io.github.enricof64.eri.tasks.data.RemoteItem
import io.github.enricof64.eri.tasks.data.TaskFields
import io.github.enricof64.eri.tasks.domain.ItemKind
import io.github.enricof64.eri.tasks.domain.TaskOps
import io.github.enricof64.eri.tasks.sync.SyncEngine
import io.github.enricof64.eri.tasks.ui.ItemsViewModel
import io.github.enricof64.eri.tasks.ui.TicketSource
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.StandardTestDispatcher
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
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** «All»: tasks stay readable offline, tickets come from the server and the last answer is kept and marked. */
@OptIn(ExperimentalCoroutinesApi::class)
class ItemsViewModelTest {
    private val dispatcher = StandardTestDispatcher()
    private val zone = TimeZone.of("Europe/Rome")
    private val nowMs = LocalDateTime(2026, 12, 2, 10, 0).toInstant(zone).toEpochMilliseconds()
    private val store = InMemoryTaskStore()
    private var ids = 0
    private val actions = TaskOps(store, { nowMs }, { "id${++ids}" }, { zone })

    @BeforeTest fun setUp() { Dispatchers.setMain(dispatcher) }
    @AfterTest fun tearDown() { Dispatchers.resetMain() }

    private val acme = ProjectChoice("pr_acme", "ACME", "Acme Care", "ws_1", "Lavoro", "work", ProjectCaps(true, true))
    private val home = ProjectChoice("pr_home", "HOME", "Casa", "ps_1", "Personale", "personal", ProjectCaps(true, false))

    private fun ticket(id: String, title: String) = RemoteItem(id = "ticket:$id", type = "ticket", title = title, status = ItemStatus("open", "todo"),
        key = "ACME-1", project = ItemProject("pr_acme", "ACME", null, "ws_1", ProjectCaps(true, true)), deepLink = "brain://work/ws_1/tickets/$id")

    private suspend fun seed() {
        store.setLists(listOf(LocalList("L1", "Inbox")))
        store.setMeta(SyncEngine.META_DEFAULT_LIST, "L1")
        actions.add(TaskFields("Bozza contratto", projectId = "pr_acme", due = "2026-12-01"), "L1")
        actions.add(TaskFields("Comprare il pane", projectId = "pr_home"), "L1")
    }

    private class Net { var down = false; var partial = false
        var tickets = listOf<RemoteItem>(); var projects = listOf<ProjectChoice>() }

    private fun vm(net: Net) = ItemsViewModel(store, { zone }, { nowMs },
        tickets = {
            if (net.down) throw BrainApiException(0, "network", "down")
            ItemsResponse(net.tickets, net.tickets.size, partial = if (net.partial) listOf(PartialSpace("ws_2", "upstream.error")) else emptyList())
        },
        projects = { if (net.down) throw BrainApiException(0, "network", "down"); ProjectChoices(net.projects) })

    @Test fun tasksAloneBeforeTheServerAnswers() = runTest(dispatcher) {
        seed()
        val vm = vm(Net())
        advanceUntilIdle()
        val ui = vm.ui.value
        assertTrue(ui.loaded)
        assertEquals(listOf("Bozza contratto", "Comprare il pane"), ui.rows.map { it.title })
        assertEquals(TicketSource.None, ui.tickets)
    }

    @Test fun liveTicketsJoinTheTasksAndAreCached() = runTest(dispatcher) {
        seed()
        val net = Net().apply { tickets = listOf(ticket("tk_1", "Login lento")); projects = listOf(acme, home) }
        val vm = vm(net)
        vm.refresh(); advanceUntilIdle()
        val ui = vm.ui.value
        assertEquals(TicketSource.Live, ui.tickets)
        assertEquals(setOf("Bozza contratto", "Comprare il pane", "Login lento"), ui.rows.map { it.title }.toSet())
        assertEquals("Acme Care", ui.rows.first { it.title == "Bozza contratto" }.projectName, "names come from the projects list")
        assertEquals(listOf("pr_acme", "pr_home"), ui.projects.map { it.id }.sorted())
        assertEquals(listOf("Login lento"), ItemsCache.decodeTickets(store.meta(ItemsCache.META_TICKETS))!!.items.map { it.title })
    }

    @Test fun offlineKeepsTheLastTicketsMarkedCachedAndTasksStayLive() = runTest(dispatcher) {
        seed()
        val net = Net().apply { tickets = listOf(ticket("tk_1", "Login lento")); projects = listOf(acme, home) }
        val vm = vm(net)
        vm.refresh(); advanceUntilIdle()
        net.down = true
        vm.refresh(); advanceUntilIdle()
        assertEquals(TicketSource.Cached, vm.ui.value.tickets)
        assertTrue("Login lento" in vm.ui.value.rows.map { it.title })
        assertEquals(listOf("pr_acme", "pr_home"), vm.ui.value.projects.map { it.id }.sorted(), "project names are kept too")
        // a task edited while offline shows at once
        actions.add(TaskFields("Nuovo offline", projectId = "pr_acme"), "L1"); advanceUntilIdle()
        assertTrue("Nuovo offline" in vm.ui.value.rows.map { it.title })
    }

    @Test fun aNewViewModelStartsFromTheCachedTickets() = runTest(dispatcher) {
        seed()
        val net = Net().apply { tickets = listOf(ticket("tk_1", "Login lento")) }
        vm(net).also { it.refresh(); advanceUntilIdle() }
        net.down = true
        val again = vm(net)
        advanceUntilIdle()
        assertEquals(TicketSource.Cached, again.ui.value.tickets)
        assertTrue("Login lento" in again.ui.value.rows.map { it.title })
    }

    @Test fun neverReachedMeansTasksOnly() = runTest(dispatcher) {
        seed()
        val net = Net().apply { down = true }
        val vm = vm(net)
        vm.refresh(); advanceUntilIdle()
        assertEquals(TicketSource.None, vm.ui.value.tickets)
        assertNull(vm.ui.value.ticketsAt)
        assertEquals(2, vm.ui.value.rows.size)
    }

    @Test fun partialSpacesAreFlagged() = runTest(dispatcher) {
        seed()
        val net = Net().apply { partial = true; tickets = listOf(ticket("tk_1", "Login lento")) }
        val vm = vm(net)
        vm.refresh(); advanceUntilIdle()
        assertTrue(vm.ui.value.partial)
    }

    @Test fun filtersApplyAndAProjectWithoutTicketsDropsTheTicketChip() = runTest(dispatcher) {
        seed()
        val net = Net().apply { tickets = listOf(ticket("tk_1", "Login lento")); projects = listOf(acme, home) }
        val vm = vm(net)
        vm.refresh(); advanceUntilIdle()
        vm.setKind(ItemKind.Ticket); advanceUntilIdle()
        assertEquals(listOf("Login lento"), vm.ui.value.rows.map { it.title })
        vm.setProject("pr_home"); advanceUntilIdle()
        assertNull(vm.ui.value.filter.kind, "a base project has only tasks: the Ticket chip gives way")
        assertEquals(listOf("Comprare il pane"), vm.ui.value.rows.map { it.title })
        assertTrue(vm.ui.value.filter.active)
        vm.clearFilters(); advanceUntilIdle()
        assertFalse(vm.ui.value.filter.active)
        assertEquals(3, vm.ui.value.rows.size)
    }
}
