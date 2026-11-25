package io.github.enricof64.eri.tasks.screens

import io.github.enricof64.eri.tasks.dictation.TaskDictation
import io.github.enricof64.eri.tasks.dictation.TaskDictationUi
import io.github.enricof64.eri.tasks.ui.TasksEnv
import io.github.enricof64.eri.tasks.ui.TasksModel
import io.github.enricof64.eri.tasks.ui.TasksState
import io.github.enricof64.eri.tasks.ui.TasksDev
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.ArrowUpward
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.Event
import androidx.compose.material.icons.rounded.Flag
import androidx.compose.material.icons.rounded.Menu
import androidx.compose.material.icons.rounded.NotificationsActive
import androidx.compose.material.icons.rounded.Repeat
import androidx.compose.material.icons.rounded.Schedule
import androidx.compose.material.icons.rounded.Search
import androidx.compose.material.icons.rounded.Tag
import androidx.compose.material.icons.rounded.WarningAmber
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Snackbar
import androidx.compose.material3.SnackbarDuration
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.SnackbarResult
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.shadow
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.github.enricof64.eri.core.sync.SyncStatus
import io.github.enricof64.eri.tasks.data.LocalList
import io.github.enricof64.eri.tasks.data.LocalTask
import io.github.enricof64.eri.tasks.data.TaskFields
import io.github.enricof64.eri.tasks.domain.BoardRow
import io.github.enricof64.eri.tasks.domain.BoardView
import io.github.enricof64.eri.tasks.domain.Dues
import io.github.enricof64.eri.tasks.domain.NaturalQuickAdd
import io.github.enricof64.eri.tasks.domain.ParsedQuickAdd
import io.github.enricof64.eri.tasks.domain.RecurrenceRules
import io.github.enricof64.eri.tasks.domain.TaskBoard
import io.github.enricof64.eri.tasks.resources.Res
import io.github.enricof64.eri.tasks.resources.*
import io.github.enricof64.eri.ui.components.BrainChip
import io.github.enricof64.eri.ui.components.BrainSearchField
import io.github.enricof64.eri.ui.components.EriOrb
import io.github.enricof64.eri.ui.components.OrbMode
import io.github.enricof64.eri.ui.components.OrbStyle
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.launch
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LifecycleEventEffect
import kotlinx.datetime.LocalDate
import kotlinx.datetime.TimeZone
import org.jetbrains.compose.resources.getString
import org.jetbrains.compose.resources.pluralStringResource
import org.jetbrains.compose.resources.stringResource

/** A one-off message for the snackbar. */
internal sealed interface TasksEvent {
    data class Added(val title: String, val listName: String?) : TasksEvent
    data class Deleted(val task: LocalTask) : TasksEvent
    /** A task completed / reopened / moved to tomorrow by a swipe: [before] is what to put back on Undo. */
    data class Changed(val before: LocalTask, val snoozed: Boolean) : TasksEvent
    data class Split(val count: Int) : TasksEvent
    data class SplitFailed(val code: String) : TasksEvent
    data object NoList : TasksEvent
}

@Composable
private fun viewTitle(v: BoardView, lists: List<LocalList>): String = when (v) {
    BoardView.Today -> stringResource(Res.string.view_today)
    BoardView.Upcoming -> stringResource(Res.string.view_upcoming)
    BoardView.Inbox -> stringResource(Res.string.view_inbox)
    BoardView.Completed -> stringResource(Res.string.view_completed)
    BoardView.Overdue -> stringResource(Res.string.view_overdue)
    BoardView.Assigned -> stringResource(Res.string.view_assigned)
    is BoardView.Label -> "#" + v.name
    is BoardView.InList -> lists.firstOrNull { it.id == v.listId }?.name.orEmpty()
    is BoardView.Search -> stringResource(Res.string.search)
}

/** «Monday 16 November · 2 of 6 done» on Today, «N tasks» elsewhere (the Done view counts what it lists). */
@Composable
private fun viewSubtitle(st: TasksState, today: LocalDate): String = when {
    st.query != null -> pluralStringResource(Res.plurals.task_count, st.rows.count { it is BoardRow.Item }, st.rows.count { it is BoardRow.Item })
    st.view == BoardView.Today -> stringResource(Res.string.today_subtitle, longDate(today), st.progress.first, st.progress.second)
    st.view == BoardView.Completed -> pluralStringResource(Res.plurals.task_count, st.rows.count { it is BoardRow.Item }, st.rows.count { it is BoardRow.Item })
    else -> pluralStringResource(Res.plurals.task_count, st.openCount, st.openCount)
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
internal fun TasksListScreen(
    env: TasksEnv,
    model: TasksModel,
    plan: PlanController,
    events: MutableSharedFlow<TasksEvent>,
    sheetId: String?,
    onSheet: (String?) -> Unit,
    onEdit: (String) -> Unit,
    onMenu: () -> Unit,
    /** SPEC §471: grows when something asks to type a new task (the widget's «+»): the quick-add line takes the focus. */
    focusTick: Int = 0,
) {
    val c = BrainTheme.colors
    val st by model.state.collectAsState()
    val planState by plan.state.collectAsState()
    val sync = env.sync?.status?.collectAsState()?.value
    val scope = rememberCoroutineScope()
    val snackbar = remember { SnackbarHostState() }
    var draft by remember { mutableStateOf(env.dev?.draft.orEmpty()) }
    var searching by remember { mutableStateOf(env.dev?.search != null) }
    var query by remember { mutableStateOf(env.dev?.search.orEmpty()) }
    var splitting by remember { mutableStateOf<String?>(null) }
    val focus = remember { FocusRequester() }
    // The orb dictates with ERI's own STT (SPEC 441/445): audio goes to the ERI server only, never to the system recogniser.
    val latestDraft by rememberUpdatedState(draft)
    val dictation = remember(env.dictation) {
        env.dictation?.takeIf { it.tools.canDictate }?.let { src -> TaskDictation(scope, src, { said -> draft = TaskDictation.insert(latestDraft, said).take(200) }) }
    }
    DisposableEffect(dictation) { onDispose { dictation?.cancel() } }
    val dictState = dictation?.state?.collectAsState()?.value ?: TaskDictationUi()
    val dictNoSpeech = stringResource(Res.string.dictation_no_speech)
    val dictFailed = stringResource(Res.string.dictation_failed)
    val dictMic = stringResource(Res.string.mic_denied)
    val dictOffline = stringResource(Res.string.dictation_offline)
    LaunchedEffect(dictState.error) {
        val msg = when (dictState.error) {
            TaskDictationUi.Error.NO_SPEECH -> dictNoSpeech
            TaskDictationUi.Error.MIC_DENIED -> dictMic
            TaskDictationUi.Error.OFFLINE -> dictOffline
            TaskDictationUi.Error.FAILED -> dictFailed
            null -> return@LaunchedEffect
        }
        dictation?.clearError()
        snackbar.showSnackbar(msg)
    }
    LaunchedEffect(focusTick) { if (focusTick > 0) runCatching { focus.requestFocus() } }
    LaunchedEffect(Unit) { env.dev?.search?.let { model.search(it) } }
    // SPEC §470: a share from another app lands in the quick-add line (as Android's ACTION_SEND); the person confirms it
    suspend fun takeShares() { env.shareDrain?.invoke()?.lastOrNull()?.let { draft = it } }
    LaunchedEffect(env) { takeShares() }
    LifecycleEventEffect(Lifecycle.Event.ON_RESUME) { scope.launch { takeShares() } }
    LaunchedEffect(events) {
        events.collect { e ->
            when (e) {
                is TasksEvent.Added -> snackbar.showSnackbar(
                    if (e.listName != null) getString(Res.string.quick_added_in, e.title, e.listName) else getString(Res.string.quick_added, e.title),
                )
                is TasksEvent.Deleted -> if (snackbar.showSnackbar(getString(Res.string.deleted), getString(Res.string.undo), duration = SnackbarDuration.Long) == SnackbarResult.ActionPerformed) {
                    env.ops.restore(e.task)
                }
                is TasksEvent.Changed -> if (snackbar.showSnackbar(
                    getString(if (e.snoozed) Res.string.snoozed_msg else Res.string.done_msg), getString(Res.string.undo), duration = SnackbarDuration.Long,
                ) == SnackbarResult.ActionPerformed) env.ops.edit(e.before.localId, listId = e.before.listId) { e.before.fields }
                TasksEvent.NoList -> snackbar.showSnackbar(getString(Res.string.no_list))
                is TasksEvent.Split -> snackbar.showSnackbar(
                    if (e.count == 0) getString(Res.string.split_none) else org.jetbrains.compose.resources.getPluralString(Res.plurals.split_added, e.count, e.count),
                )
                is TasksEvent.SplitFailed -> snackbar.showSnackbar(getString(if (e.code == "network") Res.string.split_failed_offline else Res.string.split_failed))
            }
        }
    }
    val addTo = st.addTo
    val zone = env.zone()
    val now = kotlin.time.Instant.fromEpochMilliseconds(env.clock())
    val today = TaskBoard.today(now, zone)
    // What the line means right now: the chips above the field and, on send, the task that is added.
    val listNames = remember(st.lists) { st.lists.filter { !it.readonly }.map { it.name } }
    val parsed = remember(draft, listNames) { if (draft.isBlank()) null else NaturalQuickAdd.parse(draft, now, zone, listNames) }
    val target = parsed?.listName?.let { n -> st.lists.firstOrNull { NaturalQuickAdd.fold(it.name) == NaturalQuickAdd.fold(n) } }
        ?: st.lists.firstOrNull { it.id == addTo }
    fun add() {
        val text = draft
        val q = parsed
        if (text.isBlank() || q == null) return
        if (addTo == null) { events.tryEmit(TasksEvent.NoList); return }
        draft = ""
        scope.launch {
            // On Today a new task is due today; on Upcoming nothing is guessed.
            val due = if (st.view == BoardView.Today) today.toString() else null
            env.ops.addParsed(q, addTo, due)
            events.tryEmit(TasksEvent.Added(q.title, st.lists.firstOrNull { it.id == addTo }?.name?.takeIf { st.view is BoardView.InList || q.listName != null }))
        }
    }
    fun split(t: LocalTask) {
        val s = env.splitter
        if (s == null) { events.tryEmit(TasksEvent.SplitFailed("network")); return }
        if (splitting != null) return
        splitting = t.localId
        scope.launch {
            try {
                val steps = s(t)
                val existing = (st.subtasks[t.uid] ?: emptyList())
                val have = existing.map { NaturalQuickAdd.fold(it.fields.title) }.toMutableSet()
                var pos = existing.mapNotNull { it.fields.position }.maxOrNull() ?: 0L
                var added = 0
                for (step in steps) {
                    val title = step.trim()
                    if (title.isEmpty() || !have.add(NaturalQuickAdd.fold(title))) continue
                    pos += 1024
                    env.ops.add(TaskFields(title = title, parentUid = t.uid, position = pos), t.listId)
                    added++
                }
                events.tryEmit(TasksEvent.Split(added))
            } catch (e: kotlinx.coroutines.CancellationException) {
                throw e
            } catch (e: Exception) {
                events.tryEmit(TasksEvent.SplitFailed((e as? io.github.enricof64.eri.shared.net.BrainApiException)?.code ?: "network"))
            } finally {
                splitting = null
            }
        }
    }

    Box(Modifier.fillMaxSize()) {
        Column(Modifier.fillMaxSize()) {
            // the 56 dp bar of every screen: search on the right (the menu on the left comes with the drawer)
            Row(Modifier.fillMaxWidth().statusBarsPadding().height(56.dp).padding(horizontal = 8.dp), verticalAlignment = Alignment.CenterVertically) {
                IconButton(onClick = onMenu, modifier = Modifier.size(44.dp)) {
                    Icon(Icons.Rounded.Menu, stringResource(Res.string.menu), tint = c.t1, modifier = Modifier.size(23.dp))
                }
                Spacer(Modifier.weight(1f))
                if (searching) {
                    IconButton(onClick = { searching = false; query = ""; model.search(null) }) { Icon(Icons.Rounded.Close, stringResource(Res.string.close), tint = c.t1) }
                } else {
                    IconButton(onClick = { searching = true; model.search("") }) {
                        Icon(Icons.Rounded.Search, stringResource(Res.string.search), tint = c.t1, modifier = Modifier.size(22.dp))
                    }
                }
            }
            val rows = st.rows
            val banner = syncBanner(sync)
            val showList = st.view !is BoardView.InList && st.view != BoardView.Inbox
            val showDay = st.view != BoardView.Today && st.view != BoardView.Upcoming
            LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(bottom = 150.dp)) {
                item(key = "title") {
                    if (searching) {
                        BrainSearchField(query, { query = it; model.search(it) }, stringResource(Res.string.search_hint), Modifier.padding(start = 16.dp, end = 16.dp, bottom = 14.dp))
                    } else {
                        ScreenHeading(
                            viewTitle(st.view, st.lists), viewSubtitle(st, today),
                            progress = if (st.view == BoardView.Today && st.progress.second > 0) st.progress.first.toFloat() / st.progress.second else null,
                        )
                    }
                }
                banner?.let { b -> item(key = "banner") { Banner(b) } }
                if (st.view == BoardView.Today && !searching && !planState.hidden) {
                    val overdue = st.late.size
                    val dueToday = ((st.counts["today"] ?: 0) - overdue).coerceAtLeast(0)
                    if (overdue + dueToday > 0 || planState.phase != PlanPhase.IDLE) item(key = "plan") {
                        PlanCard(
                            planState, overdue, dueToday, env.assistantName.ifBlank { stringResource(Res.string.assistant_fallback_name) },
                            onPlan = plan::make, onHide = plan::hide,
                            onOpen = { item -> scope.launch { env.store.all().firstOrNull { !it.deleted && (it.ref == item.ref || (item.id.isNotEmpty() && it.remoteId == item.id)) }?.let { onSheet(it.localId) } } },
                        )
                    }
                }
                if (st.loaded && rows.none { it is BoardRow.Item }) {
                    item(key = "empty") {
                        if (searching) {
                            Text(stringResource(if (query.isBlank()) Res.string.search_hint else Res.string.search_none), style = BrainType.body, color = c.t3,
                                modifier = Modifier.fillMaxWidth().padding(32.dp))
                        } else EmptyState(when (st.view) { BoardView.Today -> stringResource(Res.string.empty_today_hint); BoardView.Assigned -> stringResource(Res.string.assigned_empty); else -> null })
                    }
                }
                itemsIndexed(rows, key = { _, r -> when (r) { is BoardRow.Header -> "h:${r.kind}:${r.day}"; is BoardRow.Item -> "t:${r.task.localId}" } }) { i, r ->
                    when (r) {
                        is BoardRow.Header -> HeaderRow(r, today)
                        is BoardRow.Item -> {
                            val first = i == 0 || rows[i - 1] is BoardRow.Header
                            val last = i == rows.lastIndex || rows[i + 1] is BoardRow.Header
                            TaskRowItem(
                                r, st.lists, showList, showDay, today, zone, st.late[r.task.localId] ?: 0, first, last,
                                onOpen = { onSheet(r.task.localId) },
                                onToggle = { scope.launch { env.ops.setDone(r.task.localId, !r.task.fields.done); events.tryEmit(TasksEvent.Changed(r.task, false)) } },
                                onSnooze = { scope.launch { env.ops.snooze(r.task.localId); events.tryEmit(TasksEvent.Changed(r.task, true)) } },
                            )
                            if (last) Spacer(Modifier.height(10.dp))
                        }
                    }
                }
            }
        }
        if (st.view != BoardView.Completed && !searching) {
            QuickAddBar(
                draft, { draft = it.take(200) }, parsed, target, today, focus, onAdd = ::add,
                dictation = dictation, dictState = dictState,
                modifier = Modifier.align(Alignment.BottomCenter),
            )
        }
        SnackbarHost(snackbar, Modifier.align(Alignment.BottomCenter).navigationBarsPadding().imePadding().padding(bottom = 96.dp)) { data ->
            Snackbar(data, containerColor = c.t1, contentColor = c.bg, actionColor = c.bg, shape = RoundedCornerShape(14.dp))
        }
    }

    sheetId?.let { id ->
        TaskSheetHost(env, model, st, id, today, zone, splitting == id, onDismiss = { onSheet(null) }, onEdit = { onEdit(id) }, onSplit = ::split)
    }
}

/** The detail sheet of a task, following the store (sync and the add field both change it). */
@OptIn(androidx.compose.material3.ExperimentalMaterial3Api::class)
@Composable
private fun TaskSheetHost(
    env: TasksEnv, model: TasksModel, st: TasksState, localId: String, today: LocalDate, zone: TimeZone, splitting: Boolean,
    onDismiss: () -> Unit, onEdit: () -> Unit, onSplit: (LocalTask) -> Unit,
) {
    var task by remember(localId) { mutableStateOf<LocalTask?>(null) }
    var loaded by remember(localId) { mutableStateOf(false) }
    val scope = rememberCoroutineScope()
    LaunchedEffect(localId, st.rows, st.counts, st.subtasks) { task = model.task(localId); loaded = true }
    val t = task
    if (t == null || t.deleted) {
        if (loaded) LaunchedEffect(Unit) { onDismiss() }
        return
    }
    TaskSheet(
        task = t, subs = st.subtasks[t.uid].orEmpty().sortedBy { it.fields.position ?: Long.MAX_VALUE },
        list = st.lists.firstOrNull { it.id == t.listId }, today = today, zone = zone, lateDays = st.late[t.localId] ?: 0,
        onDismiss = onDismiss,
        onToggle = { x -> scope.launch { env.ops.setDone(x.localId, !x.fields.done) } },
        onAddSub = { title -> scope.launch { env.ops.addTitle(title, t.listId, parentUid = t.uid) } },
        onSnooze = { scope.launch { env.ops.snooze(t.localId) }; onDismiss() },
        onEdit = onEdit,
        splitting = splitting, onSplit = if (env.splitter != null) ({ onSplit(t) }) else null,
    )
}

/** What the sync says when it matters: offline or an error (a quiet card under the title). */
@Composable
private fun syncBanner(sync: SyncStatus?): String? = when {
    sync == null -> null
    sync.error != null -> stringResource(Res.string.sync_error, sync.error.orEmpty())
    sync.offline -> stringResource(Res.string.offline_hint)
    else -> null
}

/** Offline / not linked: a quiet card under the title. */
@Composable
internal fun Banner(text: String) {
    val c = BrainTheme.colors
    Row(
        Modifier.padding(start = 16.dp, end = 16.dp, bottom = 14.dp).fillMaxWidth().clip(RoundedCornerShape(16.dp)).background(c.s2)
            .padding(horizontal = 14.dp, vertical = 10.dp),
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        Icon(Icons.Rounded.WarningAmber, null, tint = c.t2, modifier = Modifier.size(18.dp))
        Text(text, style = BrainType.meta, color = c.t2)
    }
}

/** Orb 80 + «Nothing here» + how to add one. */
@Composable
internal fun EmptyState(hint: String?) {
    val c = BrainTheme.colors
    Column(
        Modifier.fillMaxWidth().padding(horizontal = 20.dp, vertical = 60.dp), horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        EriOrb(size = 80.dp, mode = OrbMode.IDLE, style = OrbStyle(core = 0.56f, halo = false))
        Text(stringResource(Res.string.empty_title), style = BrainType.cardTitle.copy(fontSize = BrainType.cardTitle.fontSize * 1.1f), color = c.t1)
        Text(hint ?: stringResource(Res.string.empty_hint), style = BrainType.meta.copy(fontSize = BrainType.meta.fontSize * 1.04f), color = c.t3)
    }
}

/**
 * The sticky quick-add bar (as Android's): over a fade to the background, a card with the live parse chips above the field
 * (date, time, list, priority, labels, repeat, reminder: the words they stand for are already out of the title), the field,
 * and on the right the 44 dp orb (empty field: a tap dictates with ERI's own speech-to-text; without one, it puts the cursor in the field) or the
 * send button (text).
 */
@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun QuickAddBar(
    value: String,
    onValue: (String) -> Unit,
    q: ParsedQuickAdd?,
    target: LocalList?,
    today: LocalDate,
    focus: FocusRequester,
    onAdd: () -> Unit,
    dictation: TaskDictation?,
    dictState: TaskDictationUi,
    modifier: Modifier = Modifier,
) {
    val c = BrainTheme.colors
    val shape = RoundedCornerShape(26.dp)
    val addHint = stringResource(Res.string.add_hint)
    val sendLabel = stringResource(Res.string.add_button)
    Box(
        modifier.fillMaxWidth()
            .background(Brush.verticalGradient(0f to Color.Transparent, 0.3f to c.bg, 1f to c.bg))
            .imePadding().navigationBarsPadding()
            .padding(start = 12.dp, end = 12.dp, top = 24.dp, bottom = 16.dp),
    ) {
        Column(
            Modifier.fillMaxWidth()
                .shadow(14.dp, shape, ambientColor = Color.Black.copy(alpha = 0.25f), spotColor = Color.Black.copy(alpha = 0.35f))
                .clip(shape).background(c.s1).border(1.dp, c.line2, shape)
                .padding(start = 16.dp, end = 6.dp, top = 6.dp, bottom = 6.dp),
            verticalArrangement = Arrangement.spacedBy(4.dp),
        ) {
            if (q != null) {
                val rrule = q.rrule?.let { RecurrenceRules.describe(it, isItalian()) ?: it }
                val prio = when (q.priority) { 3 -> Res.string.prio_high; 2 -> Res.string.prio_medium; 1 -> Res.string.prio_low; else -> null }
                val chipPriority = stringResource(Res.string.chip_priority)
                FlowRow(Modifier.padding(top = 8.dp, bottom = 2.dp), horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    q.due?.let { d -> MetaChip(dayChip(d.date, today), Icons.Rounded.Event, c.aqua) }
                    q.due?.time?.let { t -> MetaChip(hhmm(t.hour, t.minute), Icons.Rounded.Schedule, c.lilac) }
                    target?.let { MetaChip(it.name, null, listDot(it), dot = true) }
                    prio?.let { MetaChip(if (q.priority >= 3) chipPriority else stringResource(it), Icons.Rounded.Flag, if (q.priority >= 3) c.rose else c.t2) }
                    q.labels.forEach { MetaChip(it, Icons.Rounded.Tag, c.t2) }
                    rrule?.let { MetaChip(it, Icons.Rounded.Repeat, c.t2) }
                    q.reminderMin?.takeIf { it > 0 }?.let { MetaChip(stringResource(Res.string.chip_reminder_short, it), Icons.Rounded.NotificationsActive, c.t2) }
                }
            }
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                Box(Modifier.weight(1f).height(44.dp), contentAlignment = Alignment.CenterStart) {
                    if (value.isEmpty()) Text(stringResource(Res.string.add_hint), style = BrainType.body, color = c.t3, maxLines = 1, overflow = TextOverflow.Ellipsis)
                    BasicTextField(
                        value, onValue, singleLine = true, textStyle = BrainType.body.copy(color = c.t1), cursorBrush = SolidColor(c.t1),
                        modifier = Modifier.fillMaxWidth().focusRequester(focus).semantics { contentDescription = addHint },
                        keyboardOptions = KeyboardOptions(imeAction = ImeAction.Done), keyboardActions = KeyboardActions(onDone = { onAdd() }),
                    )
                }
                if (value.isBlank() || dictState.phase != TaskDictationUi.Phase.IDLE) {
                    val voice = stringResource(Res.string.quick_voice)
                    val orbMode = when {
                        dictState.phase == TaskDictationUi.Phase.RECORDING -> OrbMode.LISTENING
                        dictState.phase == TaskDictationUi.Phase.TRANSCRIBING -> OrbMode.THINKING
                        dictState.error != null -> OrbMode.ERROR
                        else -> OrbMode.IDLE
                    }
                    Box(
                        Modifier.size(44.dp).clip(CircleShape).clickable(role = Role.Button, onClickLabel = voice) {
                            // with a dictation the orb records; without one (dev fixture) it only puts the cursor in the field
                            if (dictation != null) dictation.toggle() else runCatching { focus.requestFocus() }
                        }.semantics { contentDescription = voice },
                        contentAlignment = Alignment.Center,
                    ) { EriOrb(size = 44.dp, mode = orbMode, style = OrbStyle.ComposerButton.copy(core = 0.62f)) }
                } else {
                    Box(
                        Modifier.size(44.dp).clip(CircleShape).background(c.t1).clickable(role = Role.Button, onClick = onAdd)
                            .semantics { contentDescription = sendLabel },
                        contentAlignment = Alignment.Center,
                    ) { Icon(Icons.Rounded.ArrowUpward, stringResource(Res.string.add_button), tint = c.bg, modifier = Modifier.size(22.dp)) }
                }
            }
        }
    }
}
