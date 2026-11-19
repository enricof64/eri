package io.github.enricof64.eri.tasks.ui

import io.github.enricof64.eri.tasks.data.LocalList
import io.github.enricof64.eri.tasks.data.LocalTask
import io.github.enricof64.eri.tasks.data.TaskStore
import io.github.enricof64.eri.tasks.data.visible
import io.github.enricof64.eri.tasks.domain.BoardRow
import io.github.enricof64.eri.tasks.domain.BoardView
import io.github.enricof64.eri.tasks.domain.NaturalQuickAdd
import io.github.enricof64.eri.tasks.domain.TaskBoard
import io.github.enricof64.eri.tasks.sync.SyncEngine
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.collectLatest
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.launch
import kotlinx.datetime.TimeZone
import kotlin.time.Instant

/** What the list screen shows: the rows of [view] and the numbers of the chips. */
data class TasksState(
    val loaded: Boolean = false,
    val view: BoardView = BoardView.Today,
    val rows: List<BoardRow> = emptyList(),
    val lists: List<LocalList> = emptyList(),
    val counts: Map<String, Int> = emptyMap(),
    val defaultListId: String? = null,
    /** The list a new task lands in: the open list view's, else the default one; null = no list known yet. */
    val addTo: String? = null,
    /** Whole days late, by local id (only overdue tasks). */
    val late: Map<String, Int> = emptyMap(),
    val subtasks: Map<String, List<LocalTask>> = emptyMap(),
    /** The search text while searching (the rows are then the matches across every list); null = not searching. */
    val query: String? = null,
    /** Open tasks of the view (the chip numbers and «N tasks»). */
    val openCount: Int = 0,
    /** Today only: tasks done today / due today, for the progress line. */
    val progress: Pair<Int, Int> = 0 to 0,
    /** The store behind the lists (`nextcloud`, `vikunja`…), once synced. */
    val backend: String? = null,
    /** The labels in use, for the drawer. */
    val labels: List<String> = emptyList(),
    /** Some list is shared with somebody: assignment and the Assigned view apply. */
    val anyShared: Boolean = false,
    /** My user id on this server (null before the first sync). */
    val me: String? = null,
)

/**
 * The state of the list screen, recomputed from the store whenever it changes (the store is the source of
 * truth: sync and edits both land there). Plain Kotlin on purpose: it runs under a plain JVM test.
 */
class TasksModel(
    private val store: TaskStore,
    private val scope: CoroutineScope,
    private val clock: () -> Long,
    private val zone: () -> TimeZone = { TimeZone.currentSystemDefault() },
    initial: BoardView = BoardView.Today,
) {
    private val view = MutableStateFlow(initial)
    private val query = MutableStateFlow<String?>(null)
    private val _state = MutableStateFlow(TasksState(view = initial))
    val state: StateFlow<TasksState> = _state.asStateFlow()

    init {
        scope.launch {
            combine(store.changes, view, query) { _, v, q -> v to q }.collectLatest { (v, q) -> _state.value = compute(v, q) }
        }
    }

    fun select(v: BoardView) { view.value = v }

    /** Starts (non-null) or ends (null) a search across all the lists. */
    fun search(q: String?) { query.value = q }

    suspend fun compute(v: BoardView, q: String? = null): TasksState {
        val now = Instant.fromEpochMilliseconds(clock())
        val tz = zone()
        val tasks = store.all()
        val lists = store.lists()
        val def = store.meta(SyncEngine.META_DEFAULT_LIST) ?: lists.firstOrNull { !it.readonly && !it.shared }?.id
        val me = store.meta(SyncEngine.META_ME)
        val rows = if (q != null) searchRows(q, tasks, tz) else TaskBoard.rows(v, tasks, def, now, tz, me, showDone = false)
        val late = tasks.filter { !it.deleted && TaskBoard.isOverdue(it, now, tz) }.associate { t ->
            val d = TaskBoard.due(t, tz)!!
            t.localId to io.github.enricof64.eri.tasks.domain.Dues.daysBetween(d.date, TaskBoard.today(now, tz)).coerceAtLeast(0)
        }
        val children = tasks.filter { !it.deleted && it.fields.parentUid != null }.groupBy { it.fields.parentUid!! }
        val addTo = (v as? BoardView.InList)?.listId?.takeIf { id -> lists.any { it.id == id && !it.readonly } } ?: def
        val today = TaskBoard.today(now, tz)
        // as on Android: every task due today (subtasks included), mine, and how many are done
        val dueToday = tasks.filter { !it.deleted && !TaskBoard.othersJob(it, me) && TaskBoard.due(it, tz)?.date == today }
        val progress = dueToday.count { it.fields.done } to dueToday.size
        // what the header counts: the open tasks of a view; the Done view counts what it lists (they are all done)
        val open = rows.count { it is BoardRow.Item && (v == BoardView.Completed || !it.task.fields.done) }
        return TasksState(true, v, rows, lists, TaskBoard.counts(tasks, def, now, tz, me), def, addTo, late, children, q, open, progress, store.meta(SyncEngine.META_BACKEND),
            TaskBoard.labels(tasks), lists.any { it.isShared }, me)
    }

    private fun searchRows(q: String, tasks: List<LocalTask>, tz: TimeZone): List<BoardRow> {
        val words = NaturalQuickAdd.fold(q).split(' ').filter { it.isNotEmpty() }
        if (words.isEmpty()) return emptyList()
        return tasks.filter { t ->
            if (t.deleted) return@filter false
            val hay = NaturalQuickAdd.fold(t.fields.title + " " + t.fields.notes + " " + t.fields.labels.joinToString(" "))
            words.all { hay.contains(it) }
        }.sortedWith(compareBy<LocalTask> { it.fields.done }.thenBy { TaskBoard.due(it, tz)?.orderKey() ?: Long.MAX_VALUE })
            .map { BoardRow.Item(it) }
    }

    suspend fun task(localId: String): LocalTask? = store.get(localId)?.takeIf { !it.deleted }

    suspend fun visibleTasks(): List<LocalTask> = store.visible()
}
