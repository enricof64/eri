package io.github.enricof64.eri.tasks.ui

import io.github.enricof64.eri.tasks.data.LocalList
import io.github.enricof64.eri.tasks.data.LocalTask
import io.github.enricof64.eri.tasks.data.TaskStore
import io.github.enricof64.eri.tasks.data.visible
import io.github.enricof64.eri.tasks.domain.BoardRow
import io.github.enricof64.eri.tasks.domain.BoardView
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
    private val _state = MutableStateFlow(TasksState(view = initial))
    val state: StateFlow<TasksState> = _state.asStateFlow()

    init {
        scope.launch {
            combine(store.changes, view) { _, v -> v }.collectLatest { _state.value = compute(it) }
        }
    }

    fun select(v: BoardView) { view.value = v }

    suspend fun compute(v: BoardView): TasksState {
        val now = Instant.fromEpochMilliseconds(clock())
        val tz = zone()
        val tasks = store.all()
        val lists = store.lists()
        val def = store.meta(SyncEngine.META_DEFAULT_LIST) ?: lists.firstOrNull { !it.readonly && !it.shared }?.id
        val me = store.meta(SyncEngine.META_ME)
        val rows = TaskBoard.rows(v, tasks, def, now, tz, me, showDone = false)
        val late = tasks.filter { !it.deleted && TaskBoard.isOverdue(it, now, tz) }.associate { t ->
            val d = TaskBoard.due(t, tz)!!
            t.localId to io.github.enricof64.eri.tasks.domain.Dues.daysBetween(d.date, TaskBoard.today(now, tz)).coerceAtLeast(0)
        }
        val children = tasks.filter { !it.deleted && it.fields.parentUid != null }.groupBy { it.fields.parentUid!! }
        val addTo = (v as? BoardView.InList)?.listId?.takeIf { id -> lists.any { it.id == id && !it.readonly } } ?: def
        return TasksState(true, v, rows, lists, TaskBoard.counts(tasks, def, now, tz, me), def, addTo, late, children)
    }

    suspend fun task(localId: String): LocalTask? = store.get(localId)?.takeIf { !it.deleted }

    suspend fun visibleTasks(): List<LocalTask> = store.visible()
}
