// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.tasks

import io.github.enricof64.eri.tasks.data.ItemProject
import io.github.enricof64.eri.tasks.data.ItemStatus
import io.github.enricof64.eri.tasks.data.LocalTask
import io.github.enricof64.eri.tasks.data.ProjectCaps
import io.github.enricof64.eri.tasks.data.ProjectChoice
import io.github.enricof64.eri.tasks.data.RemoteItem
import io.github.enricof64.eri.tasks.data.TaskFields
import io.github.enricof64.eri.tasks.domain.ItemDue
import io.github.enricof64.eri.tasks.domain.ItemFilter
import io.github.enricof64.eri.tasks.domain.ItemKind
import io.github.enricof64.eri.tasks.domain.ItemWho
import io.github.enricof64.eri.tasks.domain.ItemsView
import kotlinx.datetime.LocalDate
import kotlinx.datetime.LocalDateTime
import kotlinx.datetime.TimeZone
import kotlinx.datetime.toInstant
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** «All»: the union of the phone's tasks and the server's tickets, and its filters (pure; the same rules as `GET /v1/items`). */
class ItemsViewTest {
    private val zone = TimeZone.of("Europe/Rome")
    // Wednesday 2 December 2026, 10:00
    private val now = LocalDateTime(2026, 12, 2, 10, 0).toInstant(zone)
    private val acme = ProjectChoice("pr_acme", "ACME", "Acme Care", "ws_1", "Lavoro", "work", ProjectCaps(tasks = true, tickets = true))
    private val home = ProjectChoice("pr_home", "HOME", "Casa", "ps_1", "Personale", "personal", ProjectCaps(tasks = true, tickets = false))
    private val projects = listOf(acme, home)

    private fun task(title: String, due: String? = null, project: String? = null, priority: Int = 0, assigned: String? = null,
                     done: Boolean = false, parent: String? = null, list: String = "L1", deleted: Boolean = false) =
        LocalTask(localId = "l-$title", listId = list, uid = "u-$title", ref = "r${title.take(3)}", deleted = deleted,
            fields = TaskFields(title = title, due = due, projectId = project, priority = priority, assignedTo = assigned, done = done, parentUid = parent))

    private fun ticket(id: String, title: String, due: String? = null, priority: String = "none", assignee: String? = null,
                       category: String = "open", project: String = "pr_acme") =
        RemoteItem(id = "ticket:$id", type = "ticket", title = title, due = due, priority = priority, assignee = assignee,
            status = ItemStatus(category, category), key = "ACME-${id.takeLast(1)}", spaceId = "ws_1",
            project = ItemProject(project, "ACME", null, "ws_1", ProjectCaps(true, true)),
            deepLink = "brain://work/ws_1/tickets/$id")

    private fun rows(tasks: List<LocalTask>, tickets: List<RemoteItem>, f: ItemFilter = ItemFilter(), me: String? = "erin") =
        ItemsView.rows(tasks, tickets, projects, f, me, now, zone)

    @Test fun bothTypesInOneListInDueOrderWithTheTypeOnEachRow() {
        val r = rows(
            listOf(task("Bozza contratto", due = "2026-12-01", project = "pr_acme", priority = 3), task("Comprare il pane"), task("Ordine", due = "2026-12-09")),
            listOf(ticket("tk_1", "Login lento", due = "2026-12-02", priority = "urgent"), ticket("tk_2", "Report", due = "2026-12-20")),
        )
        assertEquals(listOf("Bozza contratto", "Login lento", "Ordine", "Report", "Comprare il pane"), r.map { it.title })
        assertEquals(listOf(ItemKind.Task, ItemKind.Ticket, ItemKind.Task, ItemKind.Ticket, ItemKind.Task), r.map { it.kind })
        val t = r.first()
        assertEquals("task:rBoz", t.id); assertEquals("l-Bozza contratto", t.localId); assertEquals("Acme Care", t.projectName); assertTrue(t.overdue)
        val k = r[1]
        assertEquals("ACME-1", k.key); assertEquals(4, k.priority); assertEquals("brain://work/ws_1/tickets/tk_1", k.link); assertNull(k.localId)
        assertFalse(k.overdue, "due today is not late: a due DAY is late from tomorrow")
    }

    @Test fun subtasksDoneDeletedAndHiddenListsStayOut() {
        val all = listOf(task("Aperto"), task("Fatto", done = true), task("Passo", parent = "u-Aperto"), task("Cancellato", deleted = true), task("Nascosto", list = "CAL"))
        assertEquals(listOf("Aperto", "Nascosto"), rows(all, emptyList()).map { it.title })
        val hidden = ItemsView.rows(all, emptyList(), projects, ItemFilter(), "erin", now, zone, setOf("CAL"))
        assertEquals(listOf("Aperto"), hidden.map { it.title })
    }

    @Test fun closedTicketsAreNotListed() {
        val r = rows(emptyList(), listOf(ticket("tk_1", "Aperto"), ticket("tk_2", "Chiuso", category = "done"), ticket("tk_3", "Annullato", category = "cancelled"),
            ticket("tk_4", "In revisione", category = "review")))
        assertEquals(listOf("Aperto", "In revisione"), r.map { it.title }.sorted())
    }

    @Test fun typeFilter() {
        val tasks = listOf(task("A")); val tickets = listOf(ticket("tk_1", "B"))
        assertEquals(listOf(ItemKind.Task), rows(tasks, tickets, ItemFilter(kind = ItemKind.Task)).map { it.kind })
        assertEquals(listOf(ItemKind.Ticket), rows(tasks, tickets, ItemFilter(kind = ItemKind.Ticket)).map { it.kind })
    }

    @Test fun projectFilterAndABaseProjectHasOnlyTasks() {
        val tasks = listOf(task("In Acme", project = "pr_acme"), task("In Casa", project = "pr_home"), task("Libero"))
        val tickets = listOf(ticket("tk_1", "Ticket Acme"))
        assertEquals(listOf("In Acme", "Ticket Acme"), rows(tasks, tickets, ItemFilter(projectId = "pr_acme")).map { it.title }.sorted())
        assertEquals(listOf("In Casa"), rows(tasks, tickets, ItemFilter(projectId = "pr_home")).map { it.title })
        assertTrue(ItemsView.ticketsPossible(projects, "pr_acme"))
        assertFalse(ItemsView.ticketsPossible(projects, "pr_home"))
        assertTrue(ItemsView.ticketsPossible(projects, null))
        assertTrue(ItemsView.ticketsPossible(projects, "pr_unknown_yet"), "an unknown project is not proof of «no tickets»")
    }

    @Test fun aProjectNoLongerVisibleKeepsTheTaskWithoutAName() {
        val r = rows(listOf(task("Orfano", project = "pr_gone")), emptyList())
        assertEquals("pr_gone", r.single().projectId); assertNull(r.single().projectName)
    }

    @Test fun dueFilters() {
        val today = LocalDate(2026, 12, 2)
        val tasks = listOf(task("Ieri", due = "2026-12-01"), task("Oggi", due = "2026-12-02"), task("Tra 7", due = "2026-12-09"),
            task("Tra 8", due = "2026-12-10"), task("Senza"), task("Oggi alle 8", due = "2026-12-02T08:00:00+01:00"))
        fun due(f: ItemDue) = rows(tasks, emptyList(), ItemFilter(due = f)).map { it.title }.toSet()
        assertEquals(setOf("Ieri"), due(ItemDue.Overdue))
        assertEquals(setOf("Oggi", "Oggi alle 8"), due(ItemDue.Today))
        assertEquals(setOf("Oggi", "Oggi alle 8", "Tra 7"), due(ItemDue.Week))
        assertEquals(setOf("Senza"), due(ItemDue.None))
        assertEquals(6, due(ItemDue.Any).size)
        assertTrue(ItemsView.dueMatches(today, ItemDue.Today, today, done = false))
        assertFalse(ItemsView.dueMatches(LocalDate(2026, 12, 1), ItemDue.Overdue, today, done = true), "done is never late")
    }

    @Test fun assigneeFilterTasksOwnedVsTicketsAssigned() {
        val tasks = listOf(task("Mio senza assegnatario"), task("Mio assegnato", assigned = "erin"), task("Di Finn", assigned = "finn"))
        val tickets = listOf(ticket("tk_1", "Mio ticket", assignee = "erin"), ticket("tk_2", "Ticket libero"), ticket("tk_3", "Ticket di Finn", assignee = "finn"))
        fun who(w: ItemWho, me: String? = "erin") = rows(tasks, tickets, ItemFilter(who = w), me).map { it.title }.toSet()
        assertEquals(setOf("Mio senza assegnatario", "Mio assegnato", "Mio ticket"), who(ItemWho.Me))
        assertEquals(setOf("Mio senza assegnatario", "Ticket libero"), who(ItemWho.Unassigned))
        assertEquals(6, who(ItemWho.Anyone).size)
        // never synced: «me» unknown, only what nobody else owns
        assertEquals(setOf("Mio senza assegnatario"), who(ItemWho.Me, me = null))
    }

    @Test fun priorityBreaksTiesAndTicketPriorityMaps() {
        val r = rows(listOf(task("Bassa", due = "2026-12-05", priority = 1), task("Alta", due = "2026-12-05", priority = 3)),
            listOf(ticket("tk_1", "Urgente", due = "2026-12-05", priority = "urgent")))
        assertEquals(listOf("Urgente", "Alta", "Bassa"), r.map { it.title })
        assertEquals(listOf(0, 1, 2, 3, 4), listOf("none", "low", "medium", "high", "urgent").map(ItemsView::ticketPriority))
        assertEquals(0, ItemsView.ticketPriority("something new"))
    }

    @Test fun filterActiveFlag() {
        assertFalse(ItemFilter().active)
        assertTrue(ItemFilter(projectId = "x").active)
    }
}
