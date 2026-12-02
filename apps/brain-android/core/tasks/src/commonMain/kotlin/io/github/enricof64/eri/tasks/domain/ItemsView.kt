// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.tasks.domain

import io.github.enricof64.eri.tasks.data.LocalTask
import io.github.enricof64.eri.tasks.data.ProjectChoice
import io.github.enricof64.eri.tasks.data.RemoteItem
import kotlinx.datetime.DateTimeUnit
import kotlinx.datetime.LocalDate
import kotlinx.datetime.TimeZone
import kotlinx.datetime.plus
import kotlin.time.Instant

/** Compito (a VTODO of the person's own store) or Ticket (a row of a work space). */
enum class ItemKind { Task, Ticket }

/** Same words as the server's `due=`: overdue (a due DAY is late from the next day), today, the next 7 days, no date. */
enum class ItemDue { Any, Overdue, Today, Week, None }

/** `me` = assigned to me, and for a task also an unassigned one (my own store); unassigned = nobody. */
enum class ItemWho { Anyone, Me, Unassigned }

data class ItemFilter(
    val kind: ItemKind? = null,
    val projectId: String? = null,
    val due: ItemDue = ItemDue.Any,
    val who: ItemWho = ItemWho.Anyone,
) {
    val active: Boolean get() = this != ItemFilter()
}

/** A row of «Tutto». [localId] is set for a task (it opens the local detail), [link] for a ticket (it opens in ERI Brain). */
data class ItemRow(
    val id: String,
    val kind: ItemKind,
    val title: String,
    val projectId: String?,
    /** The project's name when the person still sees it, else null (a deleted or no longer visible project). */
    val projectName: String?,
    val due: String?,
    /** 0 none … 3 high, 4 urgent (tickets only). */
    val priority: Int,
    val assignee: String?,
    val overdue: Boolean,
    val key: String? = null,
    val localId: String? = null,
    val link: String? = null,
)

/**
 * The union read on the phone: its own tasks (local copy, so also offline) next to the tickets of the last server answer.
 * Pure, in the phone's [zone]; the rules mirror brain-assist's `GET /v1/items` so a filter means the same on Android, iOS and
 * the web. Sub-tasks are part of their parent and not listed; done tasks are not listed (an open view).
 */
object ItemsView {

    fun rows(
        tasks: List<LocalTask>,
        tickets: List<RemoteItem>,
        projects: List<ProjectChoice>,
        filter: ItemFilter,
        me: String?,
        now: Instant,
        zone: TimeZone,
        hiddenLists: Set<String> = emptySet(),
    ): List<ItemRow> {
        val names = projects.associate { it.id to it.name }
        val today = TaskBoard.today(now, zone)
        val sel = filter.projectId
        val out = ArrayList<ItemRow>()
        if (filter.kind != ItemKind.Ticket) {
            for (t in tasks) {
                if (t.deleted || t.fields.done || t.fields.parentUid != null || t.listId in hiddenLists) continue
                if (sel != null && t.fields.projectId != sel) continue
                val due = Dues.parse(t.fields.due, zone)
                if (!dueMatches(due?.date, filter.due, today, done = false)) continue
                if (!whoMatches(t.fields.assignedTo, filter.who, me, task = true)) continue
                out += ItemRow(
                    id = "task:" + (t.ref ?: t.localId), kind = ItemKind.Task, title = t.fields.title, projectId = t.fields.projectId,
                    projectName = t.fields.projectId?.let { names[it] }, due = t.fields.due, priority = t.fields.priority,
                    assignee = t.fields.assignedTo, overdue = TaskBoard.isOverdue(t, now, zone), localId = t.localId,
                )
            }
        }
        if (filter.kind != ItemKind.Task) {
            for (t in tickets) {
                if (t.type != "ticket" || t.status.category in CLOSED) continue
                val pid = t.project?.id
                if (sel != null && pid != sel) continue
                val due = Dues.parse(t.due, zone)
                if (!dueMatches(due?.date, filter.due, today, done = false)) continue
                if (!whoMatches(t.assignee, filter.who, me, task = false)) continue
                out += ItemRow(
                    id = t.id, kind = ItemKind.Ticket, title = t.title, projectId = pid,
                    projectName = pid?.let { names[it] } ?: t.project?.name, due = t.due, priority = ticketPriority(t.priority),
                    assignee = t.assignee, overdue = due != null && due.date < today, key = t.key, link = t.deepLink,
                )
            }
        }
        return out.sortedWith(compareBy<ItemRow>(
            { Dues.parse(it.due, zone)?.orderKey() ?: Long.MAX_VALUE },
            { -it.priority },
            { it.title.lowercase() },
            { it.id },
        ))
    }

    private val CLOSED = setOf("done", "cancelled")

    fun ticketPriority(p: String): Int = when (p) { "low" -> 1; "medium" -> 2; "high" -> 3; "urgent" -> 4; else -> 0 }

    fun dueMatches(day: LocalDate?, f: ItemDue, today: LocalDate, done: Boolean): Boolean = when (f) {
        ItemDue.Any -> true
        ItemDue.None -> day == null
        else -> when {
            day == null -> false
            f == ItemDue.Overdue -> day < today && !done
            f == ItemDue.Today -> day == today
            else -> day >= today && day <= today.plus(7, DateTimeUnit.DAY)
        }
    }

    fun whoMatches(assignee: String?, f: ItemWho, me: String?, task: Boolean): Boolean = when (f) {
        ItemWho.Anyone -> true
        ItemWho.Unassigned -> assignee == null
        ItemWho.Me -> if (me == null) task && assignee == null else assignee == me || (task && assignee == null)
    }

    /** The projects worth a chip: those the person can use, a base project only when it holds a task (it has no tickets). */
    fun filterProjects(projects: List<ProjectChoice>): List<ProjectChoice> =
        projects.sortedWith(compareBy({ it.spaceName.lowercase() }, { it.name.lowercase() }))

    /** Whether a ticket can exist in the chosen project (a base project has only tasks: the Ticket chip would be empty). */
    fun ticketsPossible(projects: List<ProjectChoice>, projectId: String?): Boolean =
        projectId == null || projects.firstOrNull { it.id == projectId }?.capabilities?.tickets != false
}
