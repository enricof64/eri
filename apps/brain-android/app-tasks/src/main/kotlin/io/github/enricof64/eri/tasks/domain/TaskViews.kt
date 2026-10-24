package io.github.enricof64.eri.tasks.domain

import io.github.enricof64.eri.tasks.data.LocalList
import io.github.enricof64.eri.tasks.data.LocalTask
import java.security.MessageDigest
import java.time.LocalDate
import java.time.ZoneId
import java.time.ZonedDateTime

/** The places of the drawer. */
sealed interface TaskView {
    data object Inbox : TaskView
    data object Today : TaskView
    data object Upcoming : TaskView
    data object Overdue : TaskView
    data object Completed : TaskView
    /** Shared lists: open tasks assigned to me (§36.9). */
    data object Assigned : TaskView
    data class InList(val listId: String) : TaskView
    data class Label(val name: String) : TaskView
    data class Search(val text: String) : TaskView

    /** Serialised for `rememberSaveable` and the widget ("today", "list:<id>"…). */
    fun key(): String = when (this) {
        Inbox -> "inbox"; Today -> "today"; Upcoming -> "upcoming"; Overdue -> "overdue"; Completed -> "completed"; Assigned -> "assigned"
        is InList -> "list:$listId"; is Label -> "label:$name"; is Search -> "search:$text"
    }

    companion object {
        fun of(key: String?): TaskView = when {
            key == null -> Today
            key == "inbox" -> Inbox; key == "upcoming" -> Upcoming; key == "overdue" -> Overdue
            key == "completed" -> Completed
            key == "assigned" -> Assigned
            key.startsWith("list:") -> InList(key.removePrefix("list:"))
            key.startsWith("label:") -> Label(key.removePrefix("label:"))
            key.startsWith("search:") -> Search(key.removePrefix("search:"))
            else -> Today
        }
    }
}

/** A row of a task list on screen: a section header (a day, «Scaduti»…) or a task (with its depth). */
sealed interface Row {
    data class Header(val key: String, val day: LocalDate? = null, val overdue: Boolean = false) : Row
    data class Item(val task: LocalTask, val depth: Int = 0, val childCount: Int = 0, val childDone: Int = 0) : Row
}

/** The same 6-hex handle the server gives a task (sha1 of `list_id/id`) — what ERI calls «[a1b2c3]». */
fun taskRef(listId: String, remoteId: String): String {
    val d = MessageDigest.getInstance("SHA-1").digest("$listId/$remoteId".toByteArray())
    return d.joinToString("") { "%02x".format(it) }.take(6)
}

/** Grouping and ordering of the views (pure; tested in TaskViewsTest). */
object TaskViews {
    fun due(t: LocalTask, zone: ZoneId): Due? = Due.parse(t.fields.due, zone)

    fun isOverdue(t: LocalTask, now: ZonedDateTime): Boolean {
        val d = due(t, now.zone) ?: return false
        return !t.fields.done && when (d) {
            is Due.Day -> d.date.isBefore(now.toLocalDate())
            is Due.At -> d.at.isBefore(now)
        }
    }

    /** Manual order first (position), then due, then priority, then title. */
    fun order(zone: ZoneId): Comparator<LocalTask> = compareBy<LocalTask>(
        { it.fields.position ?: Long.MAX_VALUE },
        { due(it, zone)?.deadline(zone)?.toEpochSecond() ?: Long.MAX_VALUE },
        { -it.fields.priority },
        { it.fields.title.lowercase() },
    )

    private fun byDue(zone: ZoneId): Comparator<LocalTask> = compareBy<LocalTask>(
        { due(it, zone)?.let { d -> if (d is Due.At) d.at.toEpochSecond() else d.date.atStartOfDay(zone).toEpochSecond() } ?: Long.MAX_VALUE },
        { -it.fields.priority },
        { it.fields.position ?: Long.MAX_VALUE },
        { it.fields.title.lowercase() },
    )

    /**
     * Somebody else's job: assigned to another member of a shared list. Kept
     * out of Today / Upcoming / Overdue and their counts (still in the list
     * itself). Unknown [me] (never synced) → nothing is hidden.
     */
    fun othersJob(t: LocalTask, me: String?): Boolean =
        me != null && t.fields.assignedTo != null && t.fields.assignedTo != me

    fun rows(
        view: TaskView,
        tasks: List<LocalTask>,
        lists: List<LocalList>,
        defaultListId: String?,
        hiddenLists: Set<String>,
        now: ZonedDateTime,
        showDone: Boolean = false,
        me: String? = null,
        /** Today also keeps what was ticked off today (struck through, in time order): the day's progress stays visible. */
        doneToday: Boolean = false,
    ): List<Row> {
        val zone = now.zone
        val today = now.toLocalDate()
        val live = tasks.filter { !it.deleted && it.listId !in hiddenLists || (view is TaskView.InList && !it.deleted) }
        val listOpen = live.filter { !it.fields.done }
        val open = if (view is TaskView.InList || view == TaskView.Inbox) listOpen else listOpen.filter { !othersJob(it, me) }
        return when (view) {
            TaskView.Today -> {
                val overdue = open.filter { isOverdue(it, now) }.sortedWith(byDue(zone))
                val ticked = if (!doneToday) emptyList() else live.filter { it.fields.done && !othersJob(it, me) && due(it, zone)?.date == today }
                val todays = (open.filter { !isOverdue(it, now) && due(it, zone)?.date == today } + ticked).sortedWith(byDue(zone))
                buildList {
                    if (overdue.isNotEmpty()) { add(Row.Header("overdue", overdue = true)); overdue.forEach { add(Row.Item(it)) } }
                    if (todays.isNotEmpty()) { add(Row.Header("today", today)); todays.forEach { add(Row.Item(it)) } }
                }
            }
            TaskView.Overdue -> open.filter { isOverdue(it, now) }.sortedWith(byDue(zone)).map { Row.Item(it) }
            TaskView.Upcoming -> {
                val future = open.filter { t -> due(t, zone)?.date?.isAfter(today) == true }.sortedWith(byDue(zone))
                val horizon = today.plusDays(14)
                buildList {
                    // every day of the next two weeks gets a header (a drop target to reschedule)
                    var d = today.plusDays(1)
                    while (!d.isAfter(horizon)) {
                        add(Row.Header("day", d))
                        val day = d
                        future.filter { due(it, zone)?.date == day }.forEach { add(Row.Item(it)) }
                        d = d.plusDays(1)
                    }
                    val later = future.filter { due(it, zone)!!.date.isAfter(horizon) }
                    if (later.isNotEmpty()) { add(Row.Header("later")); later.forEach { add(Row.Item(it)) } }
                }
            }
            TaskView.Assigned -> if (me == null) emptyList()
                else listOpen.filter { it.fields.assignedTo == me }.sortedWith(byDue(zone)).map { Row.Item(it) }
            TaskView.Completed -> live.filter { it.fields.done }
                .sortedByDescending { it.fields.completedAt ?: "" }.map { Row.Item(it) }
            TaskView.Inbox -> tree(open.filter { it.listId == defaultListId }, live, zone)
            is TaskView.InList -> tree(live.filter { it.listId == view.listId && (showDone || !it.fields.done) }, live, zone)
            is TaskView.Label -> open.filter { t -> t.fields.labels.any { it.equals(view.name, ignoreCase = true) } }
                .sortedWith(byDue(zone)).map { Row.Item(it) }
            is TaskView.Search -> {
                val q = QuickAddParser.fold(view.text)
                if (q.isBlank()) emptyList()
                else live.filter { t ->
                    val hay = QuickAddParser.fold(t.fields.title + " " + t.fields.notes + " " + t.fields.labels.joinToString(" "))
                    q.split(' ').all { hay.contains(it) }
                }.sortedWith(compareBy<LocalTask> { it.fields.done }.then(byDue(zone))).map { Row.Item(it) }
            }
        }
    }

    /** Top-level tasks in manual order, each followed by its subtasks (one level of indent per level). */
    fun tree(shown: List<LocalTask>, all: List<LocalTask>, zone: ZoneId): List<Row> {
        val uids = shown.map { it.uid }.toSet()
        val children = all.filter { !it.deleted && it.fields.parentUid != null }.groupBy { it.fields.parentUid!! }
        val shownChildren = shown.filter { it.fields.parentUid != null && it.fields.parentUid in uids }.groupBy { it.fields.parentUid!! }
        val out = ArrayList<Row>()
        fun add(t: LocalTask, depth: Int) {
            val kids = children[t.uid].orEmpty()
            out += Row.Item(t, depth, kids.size, kids.count { it.fields.done })
            if (depth < 4) shownChildren[t.uid].orEmpty().sortedWith(order(zone)).forEach { add(it, depth + 1) }
        }
        shown.filter { it.fields.parentUid == null || it.fields.parentUid !in uids }.sortedWith(order(zone)).forEach { add(it, 0) }
        return out
    }

    /** «X di N fatti»: the tasks due today (mine), and how many of them are done. */
    fun todayProgress(tasks: List<LocalTask>, hiddenLists: Set<String>, now: ZonedDateTime, me: String? = null): Pair<Int, Int> {
        val today = now.toLocalDate()
        val mine = tasks.filter { !it.deleted && it.listId !in hiddenLists && !othersJob(it, me) && due(it, now.zone)?.date == today }
        return mine.count { it.fields.done } to mine.size
    }

    /** Whole days a task is late (0 = not late, or late only by hours today). */
    fun lateDays(t: LocalTask, now: ZonedDateTime): Int {
        if (!isOverdue(t, now)) return 0
        val d = due(t, now.zone) ?: return 0
        return java.time.temporal.ChronoUnit.DAYS.between(d.date, now.toLocalDate()).toInt().coerceAtLeast(0)
    }

    /** Badge counts for the drawer. */
    fun counts(tasks: List<LocalTask>, defaultListId: String?, hiddenLists: Set<String>, now: ZonedDateTime,
               me: String? = null): Map<String, Int> {
        val open = tasks.filter { !it.deleted && !it.fields.done && it.listId !in hiddenLists }
        val mine = open.filter { !othersJob(it, me) }
        val today = now.toLocalDate()
        return mapOf(
            "today" to mine.count { isOverdue(it, now) || due(it, now.zone)?.date == today },
            "overdue" to mine.count { isOverdue(it, now) },
            "upcoming" to mine.count { due(it, now.zone)?.date?.isAfter(today) == true },
            "completed" to tasks.count { !it.deleted && it.fields.done && it.listId !in hiddenLists },
            "inbox" to open.count { it.listId == defaultListId },
            "assigned" to (if (me == null) 0 else open.count { it.fields.assignedTo == me }),
        ) + open.groupBy { it.listId }.mapKeys { "list:" + it.key }.mapValues { it.value.size }
    }

    fun labels(tasks: List<LocalTask>): List<String> =
        tasks.filter { !it.deleted }.flatMap { it.fields.labels }.groupBy { it.lowercase() }
            .map { it.value.first() }.sortedBy { it.lowercase() }
}
