package io.github.enricof64.eri.tasks.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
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
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.rounded.Add
import androidx.compose.material.icons.rounded.Check
import androidx.compose.material.icons.rounded.Delete
import androidx.compose.material.icons.rounded.Repeat
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.rounded.ArrowUpward
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.Event
import androidx.compose.material.icons.rounded.Flag
import androidx.compose.material.icons.rounded.NotificationsActive
import androidx.compose.material.icons.rounded.Schedule
import androidx.compose.material.icons.rounded.Search
import androidx.compose.material.icons.rounded.Tag
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.text.input.ImeAction
import io.github.enricof64.eri.tasks.domain.NaturalQuickAdd
import io.github.enricof64.eri.tasks.domain.ParsedQuickAdd
import org.jetbrains.compose.resources.pluralStringResource
import androidx.compose.material3.DatePicker
import androidx.compose.material3.DatePickerDialog
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.rememberDatePickerState
import io.github.enricof64.eri.tasks.data.Reminder
import kotlinx.datetime.LocalTime
import kotlinx.datetime.atStartOfDayIn
import kotlinx.datetime.toLocalDateTime
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.style.TextDecoration
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.github.enricof64.eri.core.sync.SyncStatus
import io.github.enricof64.eri.tasks.data.LocalList
import io.github.enricof64.eri.tasks.data.LocalTask
import io.github.enricof64.eri.tasks.data.TaskStore
import io.github.enricof64.eri.tasks.domain.BoardRow
import io.github.enricof64.eri.tasks.domain.BoardView
import io.github.enricof64.eri.tasks.domain.DueValue
import io.github.enricof64.eri.tasks.domain.Dues
import io.github.enricof64.eri.tasks.domain.RecurrenceRules
import io.github.enricof64.eri.tasks.domain.TaskBoard
import io.github.enricof64.eri.tasks.domain.TaskOps
import io.github.enricof64.eri.tasks.resources.Res
import io.github.enricof64.eri.tasks.resources.*
import io.github.enricof64.eri.tasks.sync.SyncCoordinator
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.components.BrainChip
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.datetime.DateTimeUnit
import kotlinx.datetime.LocalDate
import kotlinx.datetime.TimeZone
import kotlinx.datetime.number
import kotlinx.datetime.plus
import org.jetbrains.compose.resources.stringArrayResource
import org.jetbrains.compose.resources.stringResource

/**
 * What the platform gives the tasks screens (SPEC §231): the phone's store and the operations on it, the sync (null =
 * no server yet, the tasks still work), a scope that outlives the screens, the clock (epoch ms) and the zone.
 */
class TasksEnv(
    val store: TaskStore,
    val ops: TaskOps,
    val sync: SyncCoordinator?,
    val scope: CoroutineScope,
    val clock: () -> Long,
    val zone: () -> TimeZone = { TimeZone.currentSystemDefault() },
    /** DEBUG SEAM: a state to open in (launch arguments of the iOS dev build); null in a normal run. */
    val dev: TasksDev? = null,
)

/** Where a debug run opens: a view key (`inbox`, `list:<id>`…), a search text, a quick-add draft, a task title to open. */
class TasksDev(val view: String? = null, val search: String? = null, val draft: String? = null, val open: String? = null)

/** ERI Task's screens on iOS: the lists and views (Today, Upcoming, Inbox, Done, one per list), quick add and the task editor. */
@Composable
fun TasksApp(env: TasksEnv) {
    var openId by remember { mutableStateOf<String?>(null) }
    val model = remember(env) { TasksModel(env.store, env.scope, env.clock, env.zone, BoardView.of(env.dev?.view)) }
    LaunchedEffect(env) {
        val title = env.dev?.open ?: return@LaunchedEffect
        delay(400)
        openId = env.store.all().firstOrNull { !it.deleted && it.fields.title == title }?.localId
    }
    LaunchedEffect(env) {
        val sync = env.sync ?: return@LaunchedEffect
        sync.refresh()
        sync.syncNow()
    }
    Box(Modifier.fillMaxSize().background(BrainTheme.colors.bg)) {
        val id = openId
        if (id == null) TasksListScreen(env, model, onOpen = { openId = it })
        else TaskEditorScreen(env, model, id, onClose = { openId = null })
    }
}

/** Shown when the app has no profile (no server yet). */
@Composable
fun NoProfileScreen() {
    val c = BrainTheme.colors
    Column(
        Modifier.fillMaxSize().background(c.bg).statusBarsPadding().padding(32.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp, Alignment.CenterVertically),
    ) {
        Text(stringResource(Res.string.no_profile_title), style = BrainType.screenTitle, color = c.t1)
        Text(stringResource(Res.string.no_profile_body), style = BrainType.body, color = c.t2)
    }
}

@Composable
private fun viewTitle(v: BoardView, lists: List<LocalList>): String = when (v) {
    BoardView.Today -> stringResource(Res.string.view_today)
    BoardView.Upcoming -> stringResource(Res.string.view_upcoming)
    BoardView.Inbox -> stringResource(Res.string.view_inbox)
    BoardView.Completed -> stringResource(Res.string.view_completed)
    is BoardView.InList -> lists.firstOrNull { it.id == v.listId }?.name.orEmpty()
}

@Composable
private fun TasksListScreen(env: TasksEnv, model: TasksModel, onOpen: (String) -> Unit) {
    val c = BrainTheme.colors
    val st by model.state.collectAsState()
    val sync = env.sync?.status?.collectAsState()?.value
    val scope = rememberCoroutineScope()
    var draft by remember { mutableStateOf(env.dev?.draft.orEmpty()) }
    var searching by remember { mutableStateOf(env.dev?.search != null) }
    var query by remember { mutableStateOf(env.dev?.search.orEmpty()) }
    LaunchedEffect(Unit) { env.dev?.search?.let { model.search(it) } }
    val addTo = st.addTo
    val zone = env.zone()
    val now = kotlin.time.Instant.fromEpochMilliseconds(env.clock())
    // What the line means right now: the chips above the field and, on send, the task that is added.
    val listNames = remember(st.lists) { st.lists.filter { !it.readonly }.map { it.name } }
    val parsed = remember(draft, listNames) { if (draft.isBlank()) null else NaturalQuickAdd.parse(draft, now, zone, listNames) }
    fun add() {
        val text = draft
        val q = parsed
        if (text.isBlank() || q == null || addTo == null) return
        draft = ""
        scope.launch {
            // On Today a new task is due today; on Upcoming nothing is guessed.
            val due = if (st.view == BoardView.Today) TaskBoard.today(now, zone).toString() else null
            env.ops.addParsed(q, addTo, due)
        }
    }
    Column(Modifier.fillMaxSize().statusBarsPadding().imePadding()) {
        Column(Modifier.padding(start = 20.dp, end = 12.dp, top = 12.dp)) {
            if (searching) {
                SearchField(query, { query = it; model.search(it) }) { searching = false; query = ""; model.search(null) }
            } else {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(viewTitle(st.view, st.lists), style = BrainType.screenTitle, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f))
                    IconButton(onClick = { searching = true; model.search("") }) { Icon(Icons.Rounded.Search, stringResource(Res.string.search), tint = c.t2) }
                }
                Text(viewSubtitle(st, now, zone), style = BrainType.meta, color = c.t3, maxLines = 1, modifier = Modifier.padding(end = 8.dp))
                if (st.view == BoardView.Today && st.progress.second > 0) {
                    Spacer(Modifier.height(8.dp))
                    Box(Modifier.padding(end = 8.dp).fillMaxWidth().height(3.dp).clip(CircleShape).background(c.line)) {
                        Box(Modifier.fillMaxWidth(st.progress.first.toFloat() / st.progress.second).height(3.dp).background(c.t1))
                    }
                }
                Spacer(Modifier.height(2.dp))
                SyncLine(sync)
            }
        }
        val tabs = remember(st.lists) { st.lists.filter { !it.readonly } }
        val chipState = rememberLazyListState()
        if (!searching) Box {
        LazyRow(
            Modifier.padding(top = 12.dp), state = chipState, contentPadding = PaddingValues(horizontal = 20.dp),
            horizontalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            item { Chip(stringResource(Res.string.view_today), st.counts["today"], st.view == BoardView.Today) { model.select(BoardView.Today) } }
            item { Chip(stringResource(Res.string.view_upcoming), st.counts["upcoming"], st.view == BoardView.Upcoming) { model.select(BoardView.Upcoming) } }
            item { Chip(stringResource(Res.string.view_inbox), st.counts["inbox"], st.view == BoardView.Inbox) { model.select(BoardView.Inbox) } }
            items(tabs.filter { it.id != st.defaultListId }, key = { it.id }) { l ->
                Chip(l.name, st.counts["list:${l.id}"], st.view == BoardView.InList(l.id)) { model.select(BoardView.InList(l.id)) }
            }
            item { Chip(stringResource(Res.string.view_completed), null, st.view == BoardView.Completed) { model.select(BoardView.Completed) } }
        }
        // a fade at the right edge while more chips are out of sight (Done sits at the end)
        if (chipState.canScrollForward) Box(
            Modifier.align(Alignment.CenterEnd).padding(top = 12.dp).width(36.dp).height(32.dp)
                .background(androidx.compose.ui.graphics.Brush.horizontalGradient(listOf(Color.Transparent, c.bg))),
        )
        }
        Box(Modifier.weight(1f).fillMaxWidth()) {
            if (st.loaded && st.rows.isEmpty()) {
                Column(Modifier.fillMaxSize().padding(32.dp), horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(6.dp, Alignment.CenterVertically)) {
                    if (searching) {
                        Text(stringResource(if (query.isBlank()) Res.string.search_hint else Res.string.search_none), style = BrainType.body, color = c.t3)
                    } else {
                        Text(stringResource(Res.string.empty_title), style = BrainType.cardTitle, color = c.t1)
                        Text(
                            stringResource(
                                when (st.view) {
                                    BoardView.Today -> Res.string.empty_today
                                    BoardView.Upcoming -> Res.string.empty_upcoming
                                    BoardView.Inbox -> Res.string.empty_inbox
                                    BoardView.Completed -> Res.string.empty_completed
                                    is BoardView.InList -> Res.string.empty_list
                                },
                            ),
                            style = BrainType.body, color = c.t3,
                        )
                        if (st.view != BoardView.Completed) Text(stringResource(Res.string.empty_hint), style = BrainType.meta, color = c.t3)
                    }
                }
            } else {
                LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(start = 16.dp, end = 16.dp, top = 12.dp, bottom = 12.dp)) {
                    items(st.rows, key = { r ->
                        when (r) { is BoardRow.Header -> "h:${r.kind}:${r.day}"; is BoardRow.Item -> "t:${r.task.localId}" }
                    }) { r ->
                        when (r) {
                            is BoardRow.Header -> HeaderRow(r)
                            is BoardRow.Item -> TaskRow(
                                r, env, st.late[r.task.localId] ?: 0,
                                onToggle = { scope.launch { env.ops.setDone(r.task.localId, !r.task.fields.done) } },
                                onOpen = { onOpen(r.task.localId) },
                            )
                        }
                    }
                }
            }
        }
        if (st.view != BoardView.Completed && !searching) {
            if (st.loaded && addTo == null) {
                Text(stringResource(Res.string.add_no_list), style = BrainType.meta, color = c.t3, modifier = Modifier.padding(horizontal = 20.dp, vertical = 8.dp))
            } else {
                QuickAddBar(draft, { draft = it.take(200) }, parsed, st.lists.firstOrNull { it.id == addTo }?.name, env, ::add)
            }
        }
    }
}

/**
 * The quick-add card (as on Android): the live chips of what the line means (date, time, list, priority, labels, repeat),
 * the field, and the round send button. The words the chips stand for are already out of the title.
 */
@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun QuickAddBar(value: String, onValue: (String) -> Unit, q: ParsedQuickAdd?, listName: String?, env: TasksEnv, onAdd: () -> Unit) {
    val c = BrainTheme.colors
    val shape = RoundedCornerShape(26.dp)
    val today = TaskBoard.today(kotlin.time.Instant.fromEpochMilliseconds(env.clock()), env.zone())
    Box(Modifier.fillMaxWidth().navigationBarsPadding().padding(start = 12.dp, end = 12.dp, top = 6.dp, bottom = 12.dp)) {
        Column(
            Modifier.fillMaxWidth().clip(shape).background(c.s1).border(1.dp, c.line2, shape)
                .padding(start = 16.dp, end = 6.dp, top = 6.dp, bottom = 6.dp),
            verticalArrangement = Arrangement.spacedBy(4.dp),
        ) {
            if (q != null) {
                val rrule = q.rrule?.let { RecurrenceRules.describe(it, isItalian()) ?: it }
                val prio = when (q.priority) { 3 -> Res.string.prio_high; 2 -> Res.string.prio_medium; 1 -> Res.string.prio_low; else -> null }
                val written = q.listName ?: listName
                FlowRow(Modifier.padding(top = 8.dp, bottom = 2.dp), horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    q.due?.let { d -> MetaChip(dayChip(d.date, today), Icons.Rounded.Event, c.aqua) }
                    q.due?.time?.let { t -> MetaChip(hhmm(t.hour, t.minute), Icons.Rounded.Schedule, c.lilac) }
                    if (written != null) MetaChip(written, null, c.t2)
                    prio?.let { MetaChip(stringResource(it), Icons.Rounded.Flag, if (q.priority >= 3) c.rose else if (q.priority == 2) c.amber else c.aqua) }
                    q.labels.forEach { MetaChip(it, Icons.Rounded.Tag, c.t2) }
                    rrule?.let { MetaChip(it, Icons.Rounded.Repeat, c.t2) }
                    q.reminderMin?.takeIf { it > 0 }?.let { MetaChip(stringResource(Res.string.chip_reminder_short, it), Icons.Rounded.NotificationsActive, c.t2) }
                }
            }
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                Box(Modifier.weight(1f).height(44.dp), contentAlignment = Alignment.CenterStart) {
                    if (value.isEmpty()) Text(stringResource(Res.string.add_hint), style = BrainType.body, color = c.t3, maxLines = 1, overflow = TextOverflow.Ellipsis)
                    BasicTextField(
                        value, onValue, singleLine = true, textStyle = BrainType.body.copy(color = c.t1),
                        cursorBrush = SolidColor(c.t1), modifier = Modifier.fillMaxWidth(),
                        keyboardOptions = KeyboardOptions(imeAction = ImeAction.Done), keyboardActions = KeyboardActions(onDone = { onAdd() }),
                    )
                }
                Box(
                    Modifier.size(44.dp).clip(CircleShape).background(if (value.isBlank()) c.line2 else c.t1)
                        .clickable(enabled = value.isNotBlank(), role = Role.Button, onClick = onAdd),
                    contentAlignment = Alignment.Center,
                ) { Icon(Icons.Rounded.ArrowUpward, stringResource(Res.string.add_button), tint = c.bg, modifier = Modifier.size(22.dp)) }
            }
        }
    }
}

@Composable
private fun MetaChip(label: String, icon: ImageVector?, tint: Color) {
    Row(
        Modifier.height(28.dp).clip(CircleShape).background(tint.copy(alpha = 0.14f)).padding(horizontal = 10.dp),
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(5.dp),
    ) {
        if (icon != null) Icon(icon, null, tint = tint, modifier = Modifier.size(14.dp))
        else Box(Modifier.size(8.dp).clip(CircleShape).background(tint))
        Text(label, style = BrainType.meta, color = BrainTheme.colors.t1, maxLines = 1)
    }
}

@Composable
private fun dayChip(d: LocalDate, today: LocalDate): String = when (d) {
    today -> stringResource(Res.string.due_today)
    today.plus(1, DateTimeUnit.DAY) -> stringResource(Res.string.due_tomorrow)
    else -> dayLabel(d)
}

private fun hhmm(h: Int, m: Int) = "${if (h < 10) "0" else ""}$h:${if (m < 10) "0" else ""}$m"

@Composable
private fun SearchField(value: String, onValue: (String) -> Unit, onClose: () -> Unit) {
    val c = BrainTheme.colors
    val focus = remember { FocusRequester() }
    LaunchedEffect(Unit) { runCatching { focus.requestFocus() } }
    Row(Modifier.fillMaxWidth().padding(end = 8.dp), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        Row(Modifier.weight(1f).height(44.dp).clip(CircleShape).background(c.s2).padding(horizontal = 14.dp), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Icon(Icons.Rounded.Search, null, tint = c.t3, modifier = Modifier.size(18.dp))
            Box(Modifier.weight(1f)) {
                if (value.isEmpty()) Text(stringResource(Res.string.search_hint), style = BrainType.body, color = c.t3)
                BasicTextField(value, onValue, singleLine = true, textStyle = BrainType.body.copy(color = c.t1), cursorBrush = SolidColor(c.t1), modifier = Modifier.fillMaxWidth().focusRequester(focus))
            }
        }
        IconButton(onClick = onClose) { Icon(Icons.Rounded.Close, stringResource(Res.string.close), tint = c.t2) }
    }
}

/** «Mon 16 Nov · 2 of 6 done» on Today, «N tasks» elsewhere. */
@Composable
private fun viewSubtitle(st: TasksState, now: kotlin.time.Instant, zone: TimeZone): String = when {
    st.query != null -> pluralStringResource(Res.plurals.task_count, st.rows.size, st.rows.size)
    st.view == BoardView.Today -> stringResource(Res.string.today_subtitle, dayLabel(TaskBoard.today(now, zone)), st.progress.first, st.progress.second)
    else -> pluralStringResource(Res.plurals.task_count, st.openCount, st.openCount)
}

@Composable
private fun SyncLine(sync: SyncStatus?) {
    val c = BrainTheme.colors
    if (sync == null) return
    val text = when {
        sync.running -> stringResource(Res.string.syncing)
        sync.error != null -> stringResource(Res.string.sync_error, sync.error.orEmpty())
        sync.offline -> stringResource(Res.string.offline_hint)
        sync.pending > 0 -> stringResource(Res.string.sync_pending, sync.pending)
        else -> stringResource(Res.string.save_synced)
    }
    Text(text, style = BrainType.mono.copy(fontSize = 11.5.sp), color = c.t3, maxLines = 2, overflow = TextOverflow.Ellipsis)
}

@Composable
private fun Chip(label: String, count: Int?, selected: Boolean, onClick: () -> Unit) =
    BrainChip(if (count != null && count > 0) "$label $count" else label, selected, onClick)

@Composable
private fun HeaderRow(h: BoardRow.Header) {
    val c = BrainTheme.colors
    val label = when (h.kind) {
        BoardRow.Kind.OVERDUE -> stringResource(Res.string.header_overdue)
        BoardRow.Kind.TODAY -> stringResource(Res.string.header_today)
        BoardRow.Kind.LATER -> stringResource(Res.string.header_later)
        BoardRow.Kind.DAY -> h.day?.let { dayLabel(it) }.orEmpty()
    }
    Text(label, style = BrainType.overline, color = if (h.kind == BoardRow.Kind.OVERDUE) c.rose else c.t3,
        modifier = Modifier.padding(start = 4.dp, top = 14.dp, bottom = 6.dp))
}

/** «Tue 13 Oct» in the phone's language (the weekday and month names are resources). */
@Composable
private fun dayLabel(d: LocalDate): String {
    val wd = stringArrayResource(Res.array.weekdays_short)
    val mo = stringArrayResource(Res.array.months_short)
    return "${wd[d.dayOfWeek.ordinal]} ${d.day} ${mo[d.month.number - 1]}"
}

@Composable
private fun dueText(d: DueValue, today: LocalDate): String {
    val day = when (d.date) {
        today -> stringResource(Res.string.due_today)
        today.plus(1, DateTimeUnit.DAY) -> stringResource(Res.string.due_tomorrow)
        else -> dayLabel(d.date)
    }
    val t = d.time ?: return day
    val hhmm = "${if (t.hour < 10) "0" else ""}${t.hour}:${if (t.minute < 10) "0" else ""}${t.minute}"
    return stringResource(Res.string.due_at, day, hhmm)
}

@Composable
private fun priorityColor(p: Int): Color? = when (p) {
    3 -> BrainTheme.colors.rose
    2 -> BrainTheme.colors.amber
    1 -> BrainTheme.colors.aqua
    else -> null
}

@Composable
private fun TaskRow(r: BoardRow.Item, env: TasksEnv, lateDays: Int, onToggle: () -> Unit, onOpen: () -> Unit) {
    val c = BrainTheme.colors
    val t = r.task
    val f = t.fields
    val zone = env.zone()
    val today = TaskBoard.today(kotlin.time.Instant.fromEpochMilliseconds(env.clock()), zone)
    val due = remember(f.due, zone) { Dues.parse(f.due, zone) }
    Row(
        Modifier.fillMaxWidth().padding(start = (r.depth * 22).dp).clip(RoundedCornerShape(12.dp))
            .clickable(role = Role.Button, onClick = onOpen).padding(vertical = 9.dp, horizontal = 4.dp),
        verticalAlignment = Alignment.Top, horizontalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        CheckCircle(f.done, priorityColor(f.priority), onToggle)
        Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(2.dp)) {
            Text(f.title, style = BrainType.body, color = if (f.done) c.t3 else c.t1, maxLines = 2, overflow = TextOverflow.Ellipsis,
                textDecoration = if (f.done) TextDecoration.LineThrough else null)
            Row(horizontalArrangement = Arrangement.spacedBy(10.dp), verticalAlignment = Alignment.CenterVertically) {
                if (due != null) Text(dueText(due, today), style = BrainType.meta, color = if (lateDays > 0) c.rose else c.t3, maxLines = 1)
                if (lateDays > 0) Text(stringResource(Res.string.late_days, lateDays), style = BrainType.meta, color = c.rose, maxLines = 1)
                if (r.childCount > 0) Text("${r.childDone}/${r.childCount}", style = BrainType.meta, color = c.t3)
                if (f.rrule != null) Icon(Icons.Rounded.Repeat, null, tint = c.t3, modifier = Modifier.size(14.dp))
            }
        }
    }
}

@Composable
private fun CheckCircle(done: Boolean, ring: Color?, onClick: () -> Unit) {
    val c = BrainTheme.colors
    Box(
        Modifier.padding(top = 2.dp).size(24.dp).clip(CircleShape)
            .then(if (done) Modifier.background(c.t1) else Modifier.border(2.dp, ring ?: c.line2, CircleShape))
            .clickable(role = Role.Checkbox, onClick = onClick),
        contentAlignment = Alignment.Center,
    ) {
        if (done) Icon(Icons.Rounded.Check, null, tint = c.bg, modifier = Modifier.size(16.dp))
    }
}

/** The task editor: autosaves a moment after every change, and when it closes. */
@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun TaskEditorScreen(env: TasksEnv, model: TasksModel, localId: String, onClose: () -> Unit) {
    val c = BrainTheme.colors
    val st by model.state.collectAsState()
    var task by remember(localId) { mutableStateOf<LocalTask?>(null) }
    var title by remember(localId) { mutableStateOf("") }
    var notes by remember(localId) { mutableStateOf("") }
    var priority by remember(localId) { mutableStateOf(0) }
    var due by remember(localId) { mutableStateOf<String?>(null) }
    var listId by remember(localId) { mutableStateOf("") }
    var rrule by remember(localId) { mutableStateOf<String?>(null) }
    var labels by remember(localId) { mutableStateOf<List<String>>(emptyList()) }
    var reminders by remember(localId) { mutableStateOf<List<Reminder>>(emptyList()) }
    var labelDraft by remember(localId) { mutableStateOf("") }
    var picking by remember(localId) { mutableStateOf(false) }
    var isDone by remember(localId) { mutableStateOf(false) }
    var loaded by remember(localId) { mutableStateOf(false) }
    var confirmDelete by remember(localId) { mutableStateOf(false) }
    var subDraft by remember(localId) { mutableStateOf("") }
    val scope = rememberCoroutineScope()
    val zone = env.zone()
    val today = TaskBoard.today(kotlin.time.Instant.fromEpochMilliseconds(env.clock()), zone)

    LaunchedEffect(localId) {
        val t = model.task(localId)
        if (t == null) { onClose(); return@LaunchedEffect }
        task = t; title = t.fields.title; notes = t.fields.notes; priority = t.fields.priority; due = t.fields.due; listId = t.listId; isDone = t.fields.done
        rrule = t.fields.rrule; labels = t.fields.labels; reminders = t.fields.reminders
        loaded = true
    }
    // What the person sees in the subtask list follows the store (sync and the add field both change it).
    val current = st.subtasks[task?.uid].orEmpty().sortedBy { it.fields.position ?: Long.MAX_VALUE }
    suspend fun save() {
        if (!loaded) return
        env.ops.edit(localId, listId = listId.takeIf { it.isNotEmpty() }) { f ->
            f.copy(title = title.trim().ifEmpty { f.title }, notes = notes, priority = priority, due = due, rrule = rrule, labels = labels, reminders = if (due == null) emptyList() else reminders)
        }
    }
    LaunchedEffect(title, notes, priority, due, listId, rrule, labels, reminders) {
        if (!loaded) return@LaunchedEffect
        delay(500)
        save()
    }
    val close: () -> Unit = { scope.launch { save(); onClose() } }

    Column(Modifier.fillMaxSize().statusBarsPadding().imePadding().navigationBarsPadding()) {
        Row(Modifier.fillMaxWidth().padding(horizontal = 8.dp, vertical = 8.dp), verticalAlignment = Alignment.CenterVertically) {
            IconButton(onClick = close) { Icon(Icons.AutoMirrored.Rounded.ArrowBack, stringResource(Res.string.close), tint = c.t1) }
            Text(stringResource(Res.string.editor_title), style = BrainType.cardTitle, color = c.t1, modifier = Modifier.weight(1f))
            IconButton(onClick = { confirmDelete = true }) { Icon(Icons.Rounded.Delete, stringResource(Res.string.delete), tint = c.t2) }
        }
        Column(Modifier.weight(1f).verticalScroll(rememberScrollState()).padding(horizontal = 20.dp), verticalArrangement = Arrangement.spacedBy(14.dp)) {
            Field(stringResource(Res.string.field_title)) {
                BasicTextField(title, { title = it }, textStyle = BrainType.cardTitle.copy(fontSize = 18.sp, color = c.t1), cursorBrush = SolidColor(c.t1), modifier = Modifier.fillMaxWidth())
            }
            Field(stringResource(Res.string.field_notes)) {
                Box(Modifier.fillMaxWidth().height(110.dp)) {
                    BasicTextField(notes, { notes = it }, textStyle = BrainType.body.copy(color = c.t1), cursorBrush = SolidColor(c.t1), modifier = Modifier.fillMaxWidth())
                }
            }
            Label(stringResource(Res.string.field_due))
            val parsed = remember(due, zone) { Dues.parse(due, zone) }
            Text(parsed?.let { dueText(it, today) } ?: stringResource(Res.string.due_none), style = BrainType.body, color = c.t1)
            LazyRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                item { BrainChip(stringResource(Res.string.due_none), parsed == null, { due = null }) }
                item { BrainChip(stringResource(Res.string.due_today), parsed?.date == today, { due = withDay(due, today, zone) }) }
                item { BrainChip(stringResource(Res.string.due_tomorrow), parsed?.date == today.plus(1, DateTimeUnit.DAY), { due = withDay(due, today.plus(1, DateTimeUnit.DAY), zone) }) }
                item { BrainChip(stringResource(Res.string.due_next_week), parsed?.date == today.plus(7, DateTimeUnit.DAY), { due = withDay(due, today.plus(7, DateTimeUnit.DAY), zone) }) }
                item { BrainChip("−1", false, { due = withDay(due, (parsed?.date ?: today).plus(-1, DateTimeUnit.DAY), zone) }) }
                item { BrainChip("+1", false, { due = withDay(due, (parsed?.date ?: today).plus(1, DateTimeUnit.DAY), zone) }) }
            }
            DueExtras(
                due = due, zone = zone, today = today, rrule = rrule, reminders = reminders, italian = isItalian(),
                onPick = { picking = true }, onDue = { due = it }, onRrule = { rrule = it }, onReminders = { reminders = it },
            )
            Label(stringResource(Res.string.field_priority))
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                BrainChip(stringResource(Res.string.prio_none), priority == 0, { priority = 0 })
                BrainChip(stringResource(Res.string.prio_low), priority == 1, { priority = 1 }, dot = c.aqua)
                BrainChip(stringResource(Res.string.prio_medium), priority == 2, { priority = 2 }, dot = c.amber)
                BrainChip(stringResource(Res.string.prio_high), priority == 3, { priority = 3 }, dot = c.rose)
            }
            val writable = st.lists.filter { !it.readonly }
            if (writable.size > 1) {
                Label(stringResource(Res.string.field_list))
                LazyRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    items(writable, key = { it.id }) { l -> BrainChip(l.name, listId == l.id, { listId = l.id }) }
                }
            }
            Label(stringResource(Res.string.field_labels))
            FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                labels.forEach { l -> BrainChip("#$l  ×", true, { labels = labels - l }) }
            }
            Row(Modifier.fillMaxWidth().height(44.dp).clip(CircleShape).background(c.s2).padding(horizontal = 16.dp), verticalAlignment = Alignment.CenterVertically) {
                Box(Modifier.weight(1f)) {
                    if (labelDraft.isEmpty()) Text(stringResource(Res.string.label_hint), style = BrainType.body, color = c.t3)
                    BasicTextField(labelDraft, { labelDraft = it.take(40) }, singleLine = true, textStyle = BrainType.body.copy(color = c.t1), cursorBrush = SolidColor(c.t1), modifier = Modifier.fillMaxWidth())
                }
                IconButton(onClick = {
                    val l = labelDraft.trim().trimStart('#')
                    if (l.isNotEmpty() && labels.none { it.equals(l, true) }) labels = labels + l
                    labelDraft = ""
                }, enabled = labelDraft.isNotBlank()) { Icon(Icons.Rounded.Add, stringResource(Res.string.add_button), tint = c.t1) }
            }
            Label(stringResource(Res.string.field_subtasks))
            Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
                current.forEach { s ->
                    Row(Modifier.fillMaxWidth().clip(RoundedCornerShape(10.dp)).padding(vertical = 6.dp), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                        CheckCircle(s.fields.done, priorityColor(s.fields.priority)) { scope.launch { env.ops.setDone(s.localId, !s.fields.done) } }
                        Text(s.fields.title, style = BrainType.body, color = if (s.fields.done) c.t3 else c.t1, modifier = Modifier.weight(1f),
                            textDecoration = if (s.fields.done) TextDecoration.LineThrough else null)
                    }
                }
                Row(Modifier.fillMaxWidth().height(44.dp).clip(CircleShape).background(c.s2).padding(horizontal = 16.dp), verticalAlignment = Alignment.CenterVertically) {
                    Box(Modifier.weight(1f)) {
                        if (subDraft.isEmpty()) Text(stringResource(Res.string.subtask_hint), style = BrainType.body, color = c.t3)
                        BasicTextField(subDraft, { subDraft = it }, singleLine = true, textStyle = BrainType.body.copy(color = c.t1), cursorBrush = SolidColor(c.t1), modifier = Modifier.fillMaxWidth())
                    }
                    IconButton(onClick = {
                        val text = subDraft
                        val parent = task ?: return@IconButton
                        if (text.isBlank()) return@IconButton
                        subDraft = ""
                        scope.launch { env.ops.addTitle(text, parent.listId, parentUid = parent.uid) }
                    }, enabled = subDraft.isNotBlank()) { Icon(Icons.Rounded.Add, stringResource(Res.string.add_button), tint = c.t1) }
                }
            }
            Spacer(Modifier.height(4.dp))
            BrainButton(
                stringResource(if (isDone) Res.string.reopen_label else Res.string.done_label), onClick = { scope.launch { save(); env.ops.setDone(localId, !isDone); onClose() } },
                icon = Icons.Rounded.Check, height = 46.dp, filled = !isDone, modifier = Modifier.fillMaxWidth(),
            )
            Spacer(Modifier.height(24.dp))
        }
    }
    if (picking) DuePickerDialog(due?.let { Dues.parse(it, zone)?.date } ?: today, onDismiss = { picking = false }) { d -> picking = false; due = withDay(due, d, zone) }
    if (confirmDelete) {
        AlertDialog(
            onDismissRequest = { confirmDelete = false },
            title = { Text(stringResource(Res.string.delete_title)) },
            text = { Text(stringResource(Res.string.delete_body)) },
            confirmButton = { TextButton(onClick = { confirmDelete = false; scope.launch { env.ops.delete(localId); onClose() } }) { Text(stringResource(Res.string.delete)) } },
            dismissButton = { TextButton(onClick = { confirmDelete = false }) { Text(stringResource(Res.string.cancel)) } },
        )
    }
}

/** The new due string for [day], keeping the time of day of [current] if it has one. */
private fun withDay(current: String?, day: LocalDate, zone: TimeZone): String =
    Dues.parse(current, zone)?.onDay(day)?.wire() ?: day.toString()

/** Italian when the app's strings are (the weekday resource is the cheapest probe that needs no platform API). */
@Composable
private fun isItalian(): Boolean = stringArrayResource(Res.array.weekdays_short).firstOrNull() == "lun"

@Composable
private fun Label(text: String) {
    Text(text, style = BrainType.overline, color = BrainTheme.colors.t3)
}

@Composable
private fun Field(label: String, content: @Composable () -> Unit) {
    val c = BrainTheme.colors
    Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
        Label(label)
        Box(Modifier.fillMaxWidth().clip(RoundedCornerShape(14.dp)).background(c.s1).border(1.dp, c.line, RoundedCornerShape(14.dp)).padding(14.dp)) { content() }
    }
}


/** What goes with the due date: time of day, repeat and reminder (the same choices as the Android editor, as chips). */
@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun DueExtras(
    due: String?, zone: TimeZone, today: LocalDate, rrule: String?, reminders: List<Reminder>, italian: Boolean,
    onPick: () -> Unit, onDue: (String?) -> Unit, onRrule: (String?) -> Unit, onReminders: (List<Reminder>) -> Unit,
) {
    val c = BrainTheme.colors
    val parsed = Dues.parse(due, zone)
    val hasTime = parsed?.time != null
    fun at(h: Int) = (parsed ?: DueValue(today, null, zone)).copy(time = LocalTime(h, 0)).wire()
    FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        BrainChip(stringResource(Res.string.due_pick), false, onPick, icon = Icons.Rounded.Event)
        BrainChip(stringResource(Res.string.time_none), parsed != null && !hasTime, { parsed?.let { onDue(it.copy(time = null).wire()) } })
        listOf(9, 12, 18).forEach { h -> BrainChip(hhmm(h, 0), parsed?.time?.let { it.hour == h && it.minute == 0 } == true, { onDue(at(h)) }) }
        // a time typed in the quick add («alle 15:30») is none of the three: shown selected so the row never looks empty
        parsed?.time?.takeIf { t -> t.minute != 0 || t.hour !in listOf(9, 12, 18) }?.let { t -> BrainChip(hhmm(t.hour, t.minute), true, {}) }
    }
    if (parsed == null) return
    Label(stringResource(Res.string.field_repeat))
    val rules = listOf(
        null to Res.string.repeat_none, "FREQ=DAILY" to Res.string.repeat_daily, "FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR" to Res.string.repeat_weekdays,
        "FREQ=WEEKLY" to Res.string.repeat_weekly, "FREQ=MONTHLY" to Res.string.repeat_monthly, "FREQ=YEARLY" to Res.string.repeat_yearly,
    )
    FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        rules.forEach { (r, label) -> BrainChip(stringResource(label), rrule == r, { onRrule(r) }) }
    }
    // a rule typed in the quick add that is none of the above (every 2 weeks, every monday and thursday…) stays and is shown
    if (rrule != null && rules.none { it.first == rrule }) {
        Text(stringResource(Res.string.repeats, RecurrenceRules.describe(rrule, italian) ?: rrule), style = BrainType.meta, color = c.t3)
    }
    Label(stringResource(Res.string.field_reminder))
    if (!hasTime) {
        Text(stringResource(Res.string.reminder_needs_time), style = BrainType.meta, color = c.t3)
    } else {
        val options = listOf(null to Res.string.reminder_none, 0 to Res.string.reminder_at_due, 10 to Res.string.reminder_10, 60 to Res.string.reminder_60, 1440 to Res.string.reminder_1440)
        val current = reminders.firstOrNull()?.beforeMin
        FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            if (current != null && options.none { it.first == current }) {
                BrainChip(stringResource(Res.string.chip_reminder_short, current), true, {})
            }
            options.forEach { (min, label) ->
                BrainChip(stringResource(label), if (min == null) reminders.isEmpty() else current == min, { onReminders(if (min == null) emptyList() else listOf(Reminder(beforeMin = min))) })
            }
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun DuePickerDialog(initial: LocalDate, onDismiss: () -> Unit, onPick: (LocalDate) -> Unit) {
    val state = rememberDatePickerState(initialSelectedDateMillis = initial.atStartOfDayIn(TimeZone.UTC).toEpochMilliseconds())
    DatePickerDialog(
        onDismissRequest = onDismiss,
        confirmButton = {
            TextButton(onClick = {
                state.selectedDateMillis?.let { onPick(kotlin.time.Instant.fromEpochMilliseconds(it).toLocalDateTime(TimeZone.UTC).date) } ?: onDismiss()
            }) { Text(stringResource(Res.string.ok)) }
        },
        dismissButton = { TextButton(onClick = onDismiss) { Text(stringResource(Res.string.cancel)) } },
    ) { DatePicker(state) }
}

/** The app's name and the first-run line for the shared onboarding (the resources are internal to this module). */
@Composable
fun tasksAppTitle(): String = stringResource(Res.string.app_title)

@Composable
fun tasksFirstRunSubtitle(): String = stringResource(Res.string.no_profile_body)
