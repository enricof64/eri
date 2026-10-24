package io.github.enricof64.eri.tasks.ui

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.tasks.data.DayPlan
import io.github.enricof64.eri.tasks.data.LocalList
import io.github.enricof64.eri.tasks.data.LocalTask
import io.github.enricof64.eri.tasks.data.ParsedRemote
import io.github.enricof64.eri.tasks.data.TaskFields
import io.github.enricof64.eri.tasks.data.TaskStore
import io.github.enricof64.eri.tasks.domain.Due
import io.github.enricof64.eri.tasks.domain.QuickAdd
import io.github.enricof64.eri.tasks.domain.QuickAddParser
import io.github.enricof64.eri.tasks.domain.Row
import io.github.enricof64.eri.tasks.domain.TaskActions
import io.github.enricof64.eri.tasks.domain.TaskView
import io.github.enricof64.eri.tasks.domain.TaskViews
import io.github.enricof64.eri.tasks.sync.SyncEngine
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.FlowPreview
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharedFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asSharedFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.collectLatest
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.serialization.json.Json
import java.time.LocalDate
import java.time.ZoneId

data class TasksUi(
    val view: TaskView = TaskView.Today,
    val rows: List<Row> = emptyList(),
    val lists: List<LocalList> = emptyList(),
    val defaultListId: String? = null,
    val hidden: Set<String> = emptySet(),
    val labels: List<String> = emptyList(),
    val counts: Map<String, Int> = emptyMap(),
    val showDone: Boolean = false,
    /** The quick-add line and what it means right now (chips under the field). */
    val quickText: String = "",
    val quick: QuickAdd? = null,
    val loaded: Boolean = false,
    /** The profile's user id once synced (assignment, «da te»). */
    val me: String? = null,
    /** «X di N fatti» of today (done, total). */
    val progress: Pair<Int, Int> = 0 to 0,
    /** Tasks added from the quick-add line in this session: «nuova» on their row. */
    val fresh: Set<String> = emptySet(),
    /** The task store behind the server (`caldav`, `vikunja`), for «Sincronizzato con Nextcloud». */
    val backend: String? = null,
    /** «Piano di oggi» (SPEC §44). */
    val plan: PlanState = PlanState(),
    /** The task ERI is splitting into steps right now («Spezza in passi»). */
    val splitting: String? = null,
)

enum class PlanPhase { IDLE, THINKING, DONE, ERROR }

/** The day plan card: its phase, the plan of today (kept for the day), dismissed for today, last error code. */
data class PlanState(
    val phase: PlanPhase = PlanPhase.IDLE,
    val plan: DayPlan? = null,
    val hidden: Boolean = false,
    val error: String? = null,
)

/** Things the screen says once (snackbar). */
sealed interface TasksEvent {
    data class Deleted(val task: LocalTask) : TasksEvent
    data class Added(val title: String, val listName: String?) : TasksEvent
    data object NoList : TasksEvent
    /** ERI added [count] steps under a task. */
    data class Split(val count: Int) : TasksEvent
    /** «Spezza in passi» did not work ([code]: `network`, `tasks.breakdown_failed`…). */
    data class SplitFailed(val code: String) : TasksEvent
}

/**
 * The list screens (Inbox / Today / Upcoming / Overdue / a list / a label /
 * search) and the quick add. Pure logic over [TaskStore] + [TaskActions]:
 * tested on the JVM with InMemoryTaskStore (TasksViewModelTest).
 */
@OptIn(FlowPreview::class)
class TasksViewModel(
    private val store: TaskStore,
    val actions: TaskActions,
    private val zone: () -> ZoneId = { ZoneId.systemDefault() },
    /** Server fallback of the parser (`/v1/tasks/parse`); null = offline / not available. */
    private val serverParse: (suspend (text: String, lists: List<String>, labels: List<String>) -> ParsedRemote?)? = null,
    initialView: TaskView = TaskView.Today,
    /** `POST /v1/tasks/plan` (throws when offline or refused); null = not available. */
    private val planner: (suspend () -> DayPlan)? = null,
    /** `POST /v1/tasks/breakdown` → the steps for a task (throws when offline or refused); null = not available. */
    private val splitter: (suspend (LocalTask) -> List<String>)? = null,
) : ViewModel() {
    private val view = MutableStateFlow(initialView)
    private val showDone = MutableStateFlow(false)
    private val _ui = MutableStateFlow(TasksUi(view = initialView))
    val ui: StateFlow<TasksUi> = _ui.asStateFlow()
    private val _events = MutableSharedFlow<TasksEvent>(extraBufferCapacity = 8)
    val events: SharedFlow<TasksEvent> = _events.asSharedFlow()

    init {
        viewModelScope.launch {
            combine(store.changes, view, showDone) { _, v, d -> v to d }.collectLatest { (v, d) -> recompute(v, d) }
        }
    }

    private suspend fun recompute(v: TaskView = view.value, d: Boolean = showDone.value) {
        val all = store.all()
        val lists = store.lists()
        val def = store.meta(SyncEngine.META_DEFAULT_LIST) ?: lists.firstOrNull { !it.readonly && !it.shared }?.id
        val hidden = store.meta(SyncEngine.META_HIDDEN_LISTS)?.split('\n')?.filter { it.isNotBlank() }?.toSet().orEmpty()
        val now = actions.now()
        val me = store.meta(SyncEngine.META_ME)
        val today = now.toLocalDate().toString()
        val saved = decodePlan(store.meta(META_PLAN))?.takeIf { it.date == today }
        val planHidden = store.meta(META_PLAN_HIDDEN) == today
        _ui.update { cur ->
            val p = cur.plan
            val plan = when {
                p.phase == PlanPhase.THINKING -> p.copy(hidden = planHidden)
                saved != null -> PlanState(PlanPhase.DONE, saved, planHidden)
                p.phase == PlanPhase.DONE -> PlanState(hidden = planHidden)          // yesterday's plan: start again
                else -> p.copy(hidden = planHidden)
            }
            cur.copy(plan = plan)
        }
        _ui.update {
            it.copy(view = v, showDone = d, lists = lists, defaultListId = def, hidden = hidden,
                rows = TaskViews.rows(v, all, lists, def, hidden, now, d, me, doneToday = true),
                labels = TaskViews.labels(all), counts = TaskViews.counts(all, def, hidden, now, me), loaded = true, me = me,
                progress = TaskViews.todayProgress(all, hidden, now, me), backend = store.meta(SyncEngine.META_BACKEND))
        }
    }

    /** The clock moved (midnight, the app came back): «today» may have changed. */
    fun tick() { viewModelScope.launch { recompute() } }

    fun show(v: TaskView) { view.value = v }
    fun setShowDone(on: Boolean) { showDone.value = on }

    // ── quick add ───────────────────────────────────────────────────────────
    fun onQuickText(text: String) {
        val lists = _ui.value.lists.map { it.name }
        _ui.update { it.copy(quickText = text, quick = if (text.isBlank()) null else QuickAddParser.parse(text, actions.now(), lists)) }
    }

    /**
     * Adds the quick-add line. The list on screen is the default target; a
     * date in a «Today» view is today when none was written. Words the phone
     * could not place go to the server's parser when online.
     */
    fun submitQuick(parentUid: String? = null) {
        val text = _ui.value.quickText.trim()
        if (text.isEmpty()) return
        _ui.update { it.copy(quickText = "", quick = null) }
        viewModelScope.launch {
            val lists = _ui.value.lists
            var q = QuickAddParser.parse(text, actions.now(), lists.map { it.name })
            if (q.uncertain && serverParse != null) {
                val r = runCatching { serverParse.invoke(text, lists.map { it.name }, _ui.value.labels) }.getOrNull()
                if (r != null) q = merge(q, r)
            }
            if (q.due == null && view.value == TaskView.Today) q = q.copy(due = Due.Day(actions.now().toLocalDate()))
            val listId = q.listName?.let { n -> lists.firstOrNull { QuickAddParser.fold(it.name) == QuickAddParser.fold(n) }?.id }
                ?: (view.value as? TaskView.InList)?.listId
            val label = (view.value as? TaskView.Label)?.name
            if (label != null && q.labels.none { it.equals(label, true) }) q = q.copy(labels = q.labels + label)
            val t = actions.add(q, listId, parentUid)
            if (t == null) _events.tryEmit(TasksEvent.NoList)
            else {
                _ui.update { it.copy(fresh = it.fresh + t.localId) }
                _events.tryEmit(TasksEvent.Added(t.fields.title, lists.firstOrNull { it.id == t.listId }?.name))
            }
        }
    }

    private fun merge(local: QuickAdd, r: ParsedRemote): QuickAdd = local.copy(
        title = r.title.ifBlank { local.title },
        due = Due.parse(r.due, zone()) ?: local.due,
        listName = r.list ?: local.listName,
        labels = (local.labels + r.labels).distinctBy { it.lowercase() },
        priority = if (r.priority > 0) r.priority else local.priority,
        rrule = r.rrule ?: local.rrule,
        reminderMin = r.reminders.firstOrNull()?.beforeMin ?: local.reminderMin,
        uncertain = false,
    )

    /** A step under [parent] (detail sheet): same list, `parent_uid` = its UID (CalDAV RELATED-TO). */
    fun addSubtask(parent: LocalTask, title: String) {
        val t = title.trim()
        if (t.isEmpty()) return
        viewModelScope.launch { actions.add(QuickAdd(title = t), parent.listId, parentUid = parent.uid) }
    }

    // ── ERI helps (§44) ─────────────────────────────────────────────────────

    /** «Pianifica la giornata»: ERI orders today's tasks; the plan is kept for the day. */
    fun makePlan() {
        val p = planner
        if (p == null) { _ui.update { it.copy(plan = it.plan.copy(phase = PlanPhase.ERROR, error = "network")) }; return }
        _ui.update { it.copy(plan = it.plan.copy(phase = PlanPhase.THINKING, error = null)) }
        viewModelScope.launch {
            try {
                val d = p()
                store.setMeta(META_PLAN, PLAN_JSON.encodeToString(DayPlan.serializer(), d))
                _ui.update { it.copy(plan = it.plan.copy(phase = PlanPhase.DONE, plan = d, error = null)) }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _ui.update { it.copy(plan = it.plan.copy(phase = PlanPhase.ERROR, error = (e as? BrainApiException)?.code ?: "network")) }
            }
        }
    }

    /** The card's ✕: hidden until tomorrow. */
    fun hidePlan() {
        viewModelScope.launch {
            store.setMeta(META_PLAN_HIDDEN, actions.now().toLocalDate().toString())
            _ui.update { it.copy(plan = it.plan.copy(hidden = true)) }
        }
    }

    /**
     * «Spezza in passi»: ERI proposes the steps, the phone writes them as sub-tasks of [t]
     * (same list, `parent_uid` = its UID, in ERI's order after the existing ones): they
     * sync like any edit, also when the answer arrives just before going offline.
     */
    fun split(t: LocalTask) {
        val s = splitter
        if (s == null) { _events.tryEmit(TasksEvent.SplitFailed("network")); return }
        if (_ui.value.splitting != null) return
        _ui.update { it.copy(splitting = t.localId) }
        viewModelScope.launch {
            try {
                val steps = s(t)
                val existing = subtasks(t.uid)
                val have = existing.map { QuickAddParser.fold(it.fields.title) }.toMutableSet()
                var pos = (existing.mapNotNull { it.fields.position }.maxOrNull() ?: 0L)
                var added = 0
                for (step in steps) {
                    val title = step.trim()
                    if (title.isEmpty() || !have.add(QuickAddParser.fold(title))) continue
                    pos += 1024
                    actions.add(TaskFields(title = title, parentUid = t.uid, position = pos), t.listId)
                    added++
                }
                _events.tryEmit(TasksEvent.Split(added))
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _events.tryEmit(TasksEvent.SplitFailed((e as? BrainApiException)?.code ?: "network"))
            } finally {
                _ui.update { it.copy(splitting = null) }
            }
        }
    }

    // ── row actions ─────────────────────────────────────────────────────────
    fun toggleDone(t: LocalTask) { viewModelScope.launch { actions.setDone(t.localId, !t.fields.done) } }
    fun snooze(t: LocalTask, to: LocalDate? = null) { viewModelScope.launch { actions.snooze(t.localId, to) } }
    fun reschedule(t: LocalTask, day: LocalDate) { viewModelScope.launch { actions.reschedule(t.localId, day) } }

    fun delete(t: LocalTask) {
        viewModelScope.launch {
            actions.delete(t.localId)
            _events.tryEmit(TasksEvent.Deleted(t))
        }
    }

    fun undoDelete(t: LocalTask) { viewModelScope.launch { actions.restore(t) } }

    fun edit(localId: String, listId: String? = null, change: (TaskFields) -> TaskFields) {
        viewModelScope.launch { actions.edit(localId, listId, change) }
    }

    /**
     * A drag ended: [order] = the task ids in their new order on screen. In
     * Upcoming the dragged task takes the day of the section it landed in.
     */
    fun dropped(dragged: LocalTask, order: List<Row>) {
        viewModelScope.launch {
            when (view.value) {
                TaskView.Upcoming, TaskView.Today -> {
                    val idx = order.indexOfFirst { it is Row.Item && it.task.localId == dragged.localId }
                    val header = order.take(maxOf(idx, 0)).lastOrNull { it is Row.Header } as? Row.Header
                    val day = header?.day
                    if (day != null && Due.parse(dragged.fields.due, zone())?.date != day) actions.reschedule(dragged.localId, day)
                }
                else -> {
                    val parent = dragged.fields.parentUid
                    val siblings = order.filterIsInstance<Row.Item>().map { it.task }.filter { it.fields.parentUid == parent }
                    actions.reorder(siblings.map { it.localId })
                }
            }
        }
    }

    // ── lists shown or hidden (calendars that hold events too) ──────────────
    fun setHidden(listId: String, hidden: Boolean) {
        viewModelScope.launch {
            val cur = _ui.value.hidden.toMutableSet()
            if (hidden) cur += listId else cur -= listId
            store.setMeta(SyncEngine.META_HIDDEN_LISTS, cur.joinToString("\n").ifEmpty { null })
        }
    }

    suspend fun task(localId: String): LocalTask? = store.get(localId)

    /** The local task behind a plan item (by the server's ref, else the remote id). */
    suspend fun taskByRef(ref: String, remoteId: String = ""): LocalTask? =
        store.all().firstOrNull { !it.deleted && (it.ref == ref || (remoteId.isNotEmpty() && it.remoteId == remoteId)) }
    suspend fun subtasks(uid: String): List<LocalTask> =
        store.all().filter { !it.deleted && it.fields.parentUid == uid }.sortedWith(TaskViews.order(zone()))

    companion object {
        const val META_PLAN = "plan.today"
        const val META_PLAN_HIDDEN = "plan.hidden"
        private val PLAN_JSON = Json { ignoreUnknownKeys = true; encodeDefaults = true }

        fun decodePlan(s: String?): DayPlan? = s?.let { runCatching { PLAN_JSON.decodeFromString(DayPlan.serializer(), it) }.getOrNull() }
    }
}
