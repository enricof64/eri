// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.tasks.domain

import io.github.enricof64.eri.tasks.data.LocalList
import io.github.enricof64.eri.tasks.data.LocalTask
import kotlinx.datetime.DateTimeUnit
import kotlinx.datetime.LocalDate
import kotlinx.datetime.TimeZone
import kotlinx.datetime.plus
import kotlinx.datetime.toLocalDateTime
import kotlin.time.Instant

/** The places of the task apps (Android and iOS): what the task list shows. */
sealed interface BoardView {
    data object Today : BoardView
    data object Upcoming : BoardView
    data object Inbox : BoardView
    data object Completed : BoardView
    data object Overdue : BoardView
    /** Open tasks assigned to me on shared lists. */
    data object Assigned : BoardView
    /** Open tasks carrying a label (case-insensitive). */
    data class Label(val name: String) : BoardView
    data class InList(val listId: String) : BoardView
    /** A search across every list (the text folded: case and accents ignored). */
    data class Search(val text: String) : BoardView

    /** Serialised for the selected-view memory. */
    fun key(): String = when (this) {
        Today -> "today"; Upcoming -> "upcoming"; Inbox -> "inbox"; Completed -> "completed"; Overdue -> "overdue"; Assigned -> "assigned"
        is Label -> "label:$name"; is InList -> "list:$listId"; is Search -> "search:$text"
    }

    companion object {
        fun of(key: String?): BoardView = when {
            key == "upcoming" -> Upcoming
            key == "inbox" -> Inbox
            key == "completed" -> Completed
            key == "overdue" -> Overdue
            key == "assigned" -> Assigned
            key != null && key.startsWith("label:") -> Label(key.removePrefix("label:"))
            key != null && key.startsWith("list:") -> InList(key.removePrefix("list:"))
            key != null && key.startsWith("search:") -> Search(key.removePrefix("search:"))
            else -> Today
        }
    }
}

/** A row on screen: a section header (overdue, a day, later) or a task with its depth. */
sealed interface BoardRow {
    enum class Kind { OVERDUE, TODAY, DAY, LATER }

    data class Header(val kind: Kind, val day: LocalDate? = null) : BoardRow
    data class Item(val task: LocalTask, val depth: Int = 0, val childCount: Int = 0, val childDone: Int = 0) : BoardRow
}

/**
 * Grouping and ordering of the views (pure, in the phone's [zone]; tested in TaskBoardTest). The rules are the
 * Android app's `TaskViews`: manual order, then due, then priority, then title; what is assigned to somebody else on a
 * shared list stays out of Today / Upcoming; subtasks hang under their parent.
 */
object TaskBoard {
    fun due(t: LocalTask, zone: TimeZone): DueValue? = Dues.parse(t.fields.due, zone)

    fun today(now: Instant, zone: TimeZone): LocalDate = now.toLocalDateTime(zone).date

    fun isOverdue(t: LocalTask, now: Instant, zone: TimeZone): Boolean {
        val d = due(t, zone) ?: return false
        if (t.fields.done) return false
        return if (d.isDay) d.date < today(now, zone) else d.deadline() < now
    }

    /** Somebody else's job: assigned to another member of a shared list. Unknown [me] (never synced) → nothing hidden. */
    fun othersJob(t: LocalTask, me: String?): Boolean = me != null && t.fields.assignedTo != null && t.fields.assignedTo != me

    fun order(zone: TimeZone): Comparator<LocalTask> = compareBy<LocalTask>(
        { it.fields.position ?: Long.MAX_VALUE },
        { due(it, zone)?.deadline()?.epochSeconds ?: Long.MAX_VALUE },
        { -it.fields.priority },
        { it.fields.title.lowercase() },
    )

    private fun byDue(zone: TimeZone): Comparator<LocalTask> = compareBy<LocalTask>(
        { due(it, zone)?.orderKey() ?: Long.MAX_VALUE },
        { -it.fields.priority },
        { it.fields.position ?: Long.MAX_VALUE },
        { it.fields.title.lowercase() },
    )

    fun rows(
        view: BoardView,
        tasks: List<LocalTask>,
        defaultListId: String?,
        now: Instant,
        zone: TimeZone,
        me: String? = null,
        /** InList: also the done ones. */
        showDone: Boolean = false,
        /** Today also keeps what was ticked off today (struck through): the day's progress stays visible. */
        doneToday: Boolean = true,
        /** Lists the person hid (calendars that hold events too): their tasks stay out, except in the list itself. */
        hiddenLists: Set<String> = emptySet(),
        /** Upcoming: a header for every one of the next 14 days (a drop target to reschedule), not just the busy ones. */
        emptyDays: Boolean = false,
        /** The dated views (Today, Overdue, Upcoming, Assigned, a label) hang a subtask under its parent; off = flat rows. */
        nestDated: Boolean = true,
    ): List<BoardRow> {
        val today = today(now, zone)
        val live = tasks.filter { !it.deleted && it.listId !in hiddenLists || (view is BoardView.InList && !it.deleted) }
        fun group(l: List<LocalTask>): List<BoardRow> = if (nestDated) nest(l, live) else l.map { BoardRow.Item(it) }
        val listOpen = live.filter { !it.fields.done }
        val open = if (view is BoardView.InList || view == BoardView.Inbox) listOpen else listOpen.filter { !othersJob(it, me) }
        return when (view) {
            BoardView.Today -> {
                val overdue = open.filter { isOverdue(it, now, zone) }.sortedWith(byDue(zone))
                val ticked = if (!doneToday) emptyList() else live.filter { it.fields.done && !othersJob(it, me) && due(it, zone)?.date == today }
                val todays = (open.filter { !isOverdue(it, now, zone) && due(it, zone)?.date == today } + ticked).sortedWith(byDue(zone))
                buildList {
                    if (overdue.isNotEmpty()) { add(BoardRow.Header(BoardRow.Kind.OVERDUE)); addAll(group(overdue)) }
                    if (todays.isNotEmpty()) { add(BoardRow.Header(BoardRow.Kind.TODAY, today)); addAll(group(todays)) }
                }
            }
            BoardView.Upcoming -> {
                val future = open.filter { t -> (due(t, zone)?.date ?: today) > today }.sortedWith(byDue(zone))
                val horizon = today.plus(14, DateTimeUnit.DAY)
                buildList {
                    // the days of the next two weeks (only those with something, unless [emptyDays])
                    var d = today.plus(1, DateTimeUnit.DAY)
                    while (d <= horizon) {
                        val day = d
                        val onDay = future.filter { due(it, zone)?.date == day }
                        if (emptyDays || onDay.isNotEmpty()) { add(BoardRow.Header(BoardRow.Kind.DAY, day)); addAll(group(onDay)) }
                        d = d.plus(1, DateTimeUnit.DAY)
                    }
                    val later = future.filter { due(it, zone)!!.date > horizon }
                    if (later.isNotEmpty()) { add(BoardRow.Header(BoardRow.Kind.LATER)); later.forEach { add(BoardRow.Item(it)) } }
                }
            }
            BoardView.Overdue -> group(open.filter { isOverdue(it, now, zone) }.sortedWith(byDue(zone)))
            BoardView.Assigned -> if (me == null) emptyList() else group(listOpen.filter { it.fields.assignedTo == me }.sortedWith(byDue(zone)))
            is BoardView.Label -> group(open.filter { t -> t.fields.labels.any { it.equals(view.name, ignoreCase = true) } }.sortedWith(byDue(zone)))
            is BoardView.Search -> search(view.text, live, zone)
            BoardView.Completed -> live.filter { it.fields.done }.sortedByDescending { it.fields.completedAt ?: "" }.map { BoardRow.Item(it) }
            BoardView.Inbox -> tree(open.filter { it.listId == defaultListId }, live, zone)
            is BoardView.InList -> tree(live.filter { it.listId == view.listId && (showDone || !it.fields.done) }, live, zone)
        }
    }

    /**
     * One group of a dated view in its own order, with a subtask moved under its parent (one level deeper) when the
     * parent is in the same group; a parent shows «done/total» of all its subtasks. A subtask whose parent is not in
     * the group stays where it is, at depth 0.
     */
    fun nest(group: List<LocalTask>, all: List<LocalTask>): List<BoardRow> {
        val uids = group.map { it.uid }.toSet()
        val children = all.filter { !it.deleted && it.fields.parentUid != null }.groupBy { it.fields.parentUid!! }
        val inGroup = group.filter { it.fields.parentUid != null && it.fields.parentUid in uids }.groupBy { it.fields.parentUid!! }
        val out = ArrayList<BoardRow>()
        fun add(t: LocalTask, depth: Int) {
            val kids = children[t.uid].orEmpty()
            out += BoardRow.Item(t, depth, kids.size, kids.count { it.fields.done })
            if (depth < 4) inGroup[t.uid].orEmpty().forEach { add(it, depth + 1) }
        }
        group.filter { it.fields.parentUid == null || it.fields.parentUid !in uids }.forEach { add(it, 0) }
        return out
    }

    /** Top-level tasks in manual order, each followed by its subtasks (one level of indent per level, at most four). */
    fun tree(shown: List<LocalTask>, all: List<LocalTask>, zone: TimeZone): List<BoardRow> {
        val uids = shown.map { it.uid }.toSet()
        val children = all.filter { !it.deleted && it.fields.parentUid != null }.groupBy { it.fields.parentUid!! }
        val shownChildren = shown.filter { it.fields.parentUid != null && it.fields.parentUid in uids }.groupBy { it.fields.parentUid!! }
        val out = ArrayList<BoardRow>()
        fun add(t: LocalTask, depth: Int) {
            val kids = children[t.uid].orEmpty()
            out += BoardRow.Item(t, depth, kids.size, kids.count { it.fields.done })
            if (depth < 4) shownChildren[t.uid].orEmpty().sortedWith(order(zone)).forEach { add(it, depth + 1) }
        }
        shown.filter { it.fields.parentUid == null || it.fields.parentUid !in uids }.sortedWith(order(zone)).forEach { add(it, 0) }
        return out
    }

    /** Badge counts: `today` (overdue + due today), `upcoming`, `inbox`, `list:<id>`, `label:<name>`; [hiddenLists] stay out. */
    fun counts(tasks: List<LocalTask>, defaultListId: String?, now: Instant, zone: TimeZone, me: String? = null,
               hiddenLists: Set<String> = emptySet()): Map<String, Int> {
        val open = tasks.filter { !it.deleted && !it.fields.done && it.listId !in hiddenLists }
        val mine = open.filter { !othersJob(it, me) }
        val today = today(now, zone)
        return mapOf(
            "today" to mine.count { isOverdue(it, now, zone) || due(it, zone)?.date == today },
            "upcoming" to mine.count { (due(it, zone)?.date ?: today) > today },
            "inbox" to open.count { it.listId == defaultListId },
            "overdue" to mine.count { isOverdue(it, now, zone) },
            "completed" to tasks.count { !it.deleted && it.fields.done && it.listId !in hiddenLists },
            "assigned" to (if (me == null) 0 else open.count { it.fields.assignedTo == me }),
        ) + open.flatMap { t -> t.fields.labels.map { "label:" + it.lowercase() } }.groupingBy { it }.eachCount() + open.groupBy { it.listId }.mapKeys { "list:" + it.key }.mapValues { it.value.size }
    }

    /** The labels in use (one spelling each, sorted), for the drawer; [includeDone] also counts the ticked-off tasks. */
    fun labels(tasks: List<LocalTask>, includeDone: Boolean = false): List<String> =
        tasks.filter { !it.deleted && (includeDone || !it.fields.done) }.flatMap { it.fields.labels }.groupBy { it.lowercase() }
            .map { it.value.first() }.sortedBy { it.lowercase() }

    /** «X of N done»: the tasks due today (mine, [hiddenLists] out, subtasks included) and how many of them are done. */
    fun todayProgress(tasks: List<LocalTask>, hiddenLists: Set<String>, now: Instant, zone: TimeZone, me: String? = null): Pair<Int, Int> {
        val today = today(now, zone)
        val mine = tasks.filter { !it.deleted && it.listId !in hiddenLists && !othersJob(it, me) && due(it, zone)?.date == today }
        return mine.count { it.fields.done } to mine.size
    }

    /** Whole days a task is late (0 = not late, or late only by hours today). */
    fun lateDays(t: LocalTask, now: Instant, zone: TimeZone): Int {
        if (!isOverdue(t, now, zone)) return 0
        val d = due(t, zone) ?: return 0
        return Dues.daysBetween(d.date, today(now, zone)).coerceAtLeast(0)
    }

    /** The matches of [text] across the given tasks (every word, folded, in title / notes / labels); open ones first. */
    fun search(text: String, tasks: List<LocalTask>, zone: TimeZone): List<BoardRow> {
        val q = NaturalQuickAdd.fold(text)
        if (q.isBlank()) return emptyList()
        return tasks.filter { t ->
            val hay = NaturalQuickAdd.fold(t.fields.title + " " + t.fields.notes + " " + t.fields.labels.joinToString(" "))
            q.split(' ').all { hay.contains(it) }
        }.sortedWith(compareBy<LocalTask> { it.fields.done }.then(byDue(zone))).map { BoardRow.Item(it) }
    }

    /** The lists the person can add to, in the server's order. */
    fun writable(lists: List<LocalList>): List<LocalList> = lists.filter { !it.readonly }
}
