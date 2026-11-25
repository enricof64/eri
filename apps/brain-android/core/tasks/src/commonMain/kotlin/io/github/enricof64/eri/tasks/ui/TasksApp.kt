package io.github.enricof64.eri.tasks.ui

import io.github.enricof64.eri.tasks.screens.*
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.material3.DrawerValue
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.ModalDrawerSheet
import androidx.compose.material3.ModalNavigationDrawer
import androidx.compose.material3.rememberDrawerState
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.width
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.RectangleShape
import io.github.enricof64.eri.tasks.data.LocalList
import androidx.compose.material3.Text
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
import androidx.compose.ui.unit.dp
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LifecycleEventEffect
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.tasks.data.DayPlan
import io.github.enricof64.eri.tasks.data.LocalTask
import io.github.enricof64.eri.tasks.data.TaskFields
import io.github.enricof64.eri.tasks.data.TaskStore
import io.github.enricof64.eri.tasks.data.TasksApi
import io.github.enricof64.eri.tasks.data.WorkTaskRules
import io.github.enricof64.eri.tasks.data.WorkTasks
import io.github.enricof64.eri.tasks.domain.BoardView
import io.github.enricof64.eri.tasks.domain.NaturalQuickAdd
import io.github.enricof64.eri.tasks.domain.TaskBoard
import io.github.enricof64.eri.tasks.domain.TaskOps
import io.github.enricof64.eri.tasks.resources.Res
import io.github.enricof64.eri.tasks.resources.*
import io.github.enricof64.eri.tasks.sync.SyncCoordinator
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.launch
import kotlinx.datetime.TimeZone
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
    /** What the assistant is called in «ERI can order them around your appointments» (the server's name, else a generic one). */
    val assistantName: String = "",
    /** `POST /v1/tasks/plan` for «Plan the day» (throws when offline or refused); null = no server. */
    val planner: (suspend () -> DayPlan)? = null,
    /** `POST /v1/tasks/breakdown` for «Break into steps»: the steps ERI proposes; null = no server. */
    val splitter: (suspend (LocalTask) -> List<String>)? = null,
    /** The server API for the list calls (new, rename, delete, share, notify) and the sync status; null = no server. */
    val api: (suspend () -> TasksApi)? = null,
    /** Extra block of the settings screen (reminders on iOS); null = none. */
    val remindersSection: (@Composable () -> Unit)? = null,
    /** The phone's notifications for the reminders of the tasks (SPEC §401); null = none (the dev fixture, tests). */
    val reminders: io.github.enricof64.eri.tasks.reminders.ReminderController? = null,
    /** The account card of the settings screen (who is signed in, change token, sign out); null = none. */
    val accountSection: (@Composable () -> Unit)? = null,
    /** The quick-add orb dictates with ERI's own speech-to-text (SPEC 441/445); null = the orb only puts the cursor in the field. */
    val dictation: io.github.enricof64.eri.tasks.dictation.TaskDictationSource? = null,
    /** SPEC §470: the titles the share extension left for this app, for the quick-add line; each call hands them over once. Null = no extension. */
    val shareDrain: (suspend () -> List<String>)? = null,
    /** SPEC §471: taps on the widget: `new` (focus the quick-add line) or a task's local id (open it); each value is delivered once. Null = no widget. */
    val linkRequests: kotlinx.coroutines.flow.Flow<String>? = null,
)

/** Where a debug run opens: a view key (`inbox`, `list:<id>`…), a search text, a quick-add draft, a task title to open (sheet, or [editor]). */
class TasksDev(
    val view: String? = null,
    val search: String? = null,
    val draft: String? = null,
    val open: String? = null,
    val editor: Boolean = false,
    /** Open the drawer / the settings screen at launch. */
    val drawer: Boolean = false,
    val settings: Boolean = false,
)

/** ERI Task's screens on iOS: the lists and views, quick add, the task sheet over the list and the full task editor. */
@Composable
fun TasksApp(env: TasksEnv) {
    /** The task in the detail sheet. */
    var sheetId by remember { mutableStateOf<String?>(null) }
    /** The task in the full editor (reached from the sheet). */
    var editId by remember { mutableStateOf<String?>(null) }
    val model = remember(env) { TasksModel(env.store, env.scope, env.clock, env.zone, BoardView.of(env.dev?.view)) }
    val plan = remember(env) {
        PlanController(env.store, env.scope, today = { TaskBoard.today(kotlin.time.Instant.fromEpochMilliseconds(env.clock()), env.zone()).toString() }, planner = env.planner)
    }
    LaunchedEffect(env) { plan.load() }
    LaunchedEffect(env) {
        val title = env.dev?.open ?: return@LaunchedEffect
        delay(400)
        val id = env.store.all().firstOrNull { !it.deleted && it.fields.title == title }?.localId
        if (env.dev.editor) editId = id else sheetId = id
    }
    LaunchedEffect(env) {
        val sync = env.sync ?: return@LaunchedEffect
        sync.refresh()
        sync.syncNow()
    }
    // A tap on a reminder opens its task.
    LaunchedEffect(env) { env.reminders?.opened?.collect { id -> editId = null; sheetId = id } }
    // Coming back to the front: pull what other devices changed (iOS cannot sync in the background without push) and
    // redo the notifications (the permission may have changed in the system settings).
    LifecycleEventEffect(Lifecycle.Event.ON_RESUME) {
        env.scope.launch {
            runCatching { env.sync?.syncNow() }
            runCatching { env.reminders?.refresh() }
        }
    }
    val events = remember(env) { MutableSharedFlow<io.github.enricof64.eri.tasks.screens.TasksEvent>(extraBufferCapacity = 8) }
    val st by model.state.collectAsState()
    val drawer = rememberDrawerState(if (env.dev?.drawer == true) DrawerValue.Open else DrawerValue.Closed)
    val scope = rememberCoroutineScope()
    var settings by remember { mutableStateOf(env.dev?.settings == true) }
    var newList by remember { mutableStateOf(false) }
    var editing by remember { mutableStateOf<LocalList?>(null) }
    var deleting by remember { mutableStateOf<LocalList?>(null) }
    var sharing by remember { mutableStateOf<LocalList?>(null) }
    // «Work: assigned to me»: read from the server when shown, listed in the drawer only when the person turned it on
    var work by remember(env) { mutableStateOf<WorkTasks?>(null) }
    var workError by remember(env) { mutableStateOf<String?>(null) }
    var workOpen by remember { mutableStateOf(false) }
    val workFailed = stringResource(Res.string.work_list_error, "%s")
    suspend fun loadWork() {
        val api = env.api ?: return
        try { work = api().work(); workError = null } catch (e: CancellationException) { throw e } catch (e: Exception) {
            workError = workFailed.replace("%s", (e as? BrainApiException)?.message ?: e.message ?: "?")
        }
    }
    LaunchedEffect(env, workOpen) { if (env.api != null) loadWork() }
    val sync = env.sync?.status?.collectAsState()?.value
    val c = BrainTheme.colors
    val store = if (st.backend?.startsWith("vikunja") == true) stringResource(Res.string.sync_store_vikunja) else stringResource(Res.string.sync_store_nextcloud)
    val syncLine = when {
        sync == null -> stringResource(Res.string.sync_offline)
        sync.running -> stringResource(Res.string.syncing)
        sync.error != null && sync.error != "network" -> stringResource(Res.string.sync_error_short)
        sync.offline -> if (sync.pending > 0) stringResource(Res.string.sync_offline_pending, sync.pending) else stringResource(Res.string.sync_offline)
        else -> stringResource(Res.string.sync_ok, store)
    }
    val syncDot = when {
        sync == null || sync.offline -> SyncDot.OFFLINE
        sync.error != null && sync.error != "network" -> SyncDot.ERROR
        else -> SyncDot.OK
    }
    // SPEC §471: a tap on the widget («+», a row)
    var newTick by remember { mutableStateOf(0) }
    LaunchedEffect(env) {
        env.linkRequests?.collect { k ->
            editId = null; settings = false; workOpen = false
            if (k == "new") { sheetId = null; newTick++ } else sheetId = k
        }
    }
    ModalNavigationDrawer(
        drawerState = drawer,
        scrimColor = Color.Black.copy(alpha = 0.45f),
        gesturesEnabled = editId == null && !settings,
        drawerContent = {
            ModalDrawerSheet(drawerContainerColor = c.bg, drawerContentColor = c.t1, drawerShape = RectangleShape, windowInsets = WindowInsets(0), modifier = Modifier.width(296.dp)) {
                TasksDrawerBody(
                    st.view, st.lists, emptySet(), st.labels, st.counts, st.me, stringResource(Res.string.app_title),
                    online = env.api != null && sync?.offline != true, syncLine = syncLine, syncDot = syncDot,
                    onPick = { v -> workOpen = false; model.select(v); model.search(null); scope.launch { drawer.close() } },
                    onNewList = { newList = true }, onEdit = { editing = it }, onDelete = { deleting = it }, onShare = { sharing = it; scope.launch { drawer.close() } },
                    onSettings = { settings = true; scope.launch { drawer.close() } },
                    workCount = work?.takeIf(WorkTaskRules::inDrawer)?.items?.size, work = workOpen,
                    onWork = { workOpen = true; scope.launch { drawer.close() } }, labelCounts = true,
                )
            }
        },
    ) {
        Box(Modifier.fillMaxSize().background(c.bg)) {
            // the list stays composed under the editor: the snackbar of a delete (with its Undo) lands on it
            if (workOpen) WorkListScreen(work, workError, onMenu = { scope.launch { drawer.open() } }) else TasksListScreen(env, model, plan, events, sheetId, onSheet = { sheetId = it }, onEdit = { sheetId = null; editId = it }, onMenu = { scope.launch { drawer.open() } }, focusTick = newTick)
            editId?.let { id ->
                Box(Modifier.fillMaxSize().background(c.bg)) { TaskEditorScreen(env, model, events, id, onClose = { editId = null }) }
            }
            if (settings) Box(Modifier.fillMaxSize().background(c.bg)) { TaskSettingsScreen(env, model, onBack = { settings = false }, reminders = env.remindersSection, onWorkChanged = { w -> work = w; if (!WorkTaskRules.inDrawer(w)) workOpen = false }) }
        }
    }
    val afterListChange: () -> Unit = { scope.launch { runCatching { env.sync?.syncNow(force = true) } } }
    if (newList) NewListDialog(env.api) { made, id ->
        newList = false
        if (made) scope.launch {
            runCatching { env.sync?.syncNow(force = true) }
            if (id != null) { model.select(BoardView.InList(id)); drawer.close() }
        }
    }
    sharing?.let { l -> ShareListDialog(env.api, l) { sharing = null; afterListChange() } }
    editing?.let { l -> EditListDialog(env.api, l) { changed -> editing = null; if (changed) afterListChange() } }
    deleting?.let { l ->
        DeleteListDialog(env.api, l, st.counts["list:" + l.id] ?: 0) { deleted ->
            deleting = null
            if (deleted) { if (st.view == BoardView.InList(l.id)) model.select(BoardView.Today); afterListChange() }
        }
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

/** The app's name and the first-run line for the shared onboarding (the resources are internal to this module). */
@Composable
fun tasksAppTitle(): String = stringResource(Res.string.app_title)

@Composable
fun tasksFirstRunSubtitle(): String = stringResource(Res.string.no_profile_body)
