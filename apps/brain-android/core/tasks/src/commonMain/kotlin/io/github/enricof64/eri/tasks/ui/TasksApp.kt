package io.github.enricof64.eri.tasks.ui

import io.github.enricof64.eri.tasks.screens.*
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.material3.ExperimentalMaterial3Api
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
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.tasks.data.DayPlan
import io.github.enricof64.eri.tasks.data.LocalTask
import io.github.enricof64.eri.tasks.data.TaskFields
import io.github.enricof64.eri.tasks.data.TaskStore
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
)

/** Where a debug run opens: a view key (`inbox`, `list:<id>`…), a search text, a quick-add draft, a task title to open (sheet, or [editor]). */
class TasksDev(
    val view: String? = null,
    val search: String? = null,
    val draft: String? = null,
    val open: String? = null,
    val editor: Boolean = false,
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
    val events = remember(env) { MutableSharedFlow<TasksEvent>(extraBufferCapacity = 8) }
    Box(Modifier.fillMaxSize().background(BrainTheme.colors.bg)) {
        // the list stays composed under the editor: the snackbar of a delete (with its Undo) lands on it
        TasksListScreen(env, model, plan, events, sheetId, onSheet = { sheetId = it }, onEdit = { sheetId = null; editId = it })
        editId?.let { id ->
            Box(Modifier.fillMaxSize().background(BrainTheme.colors.bg)) { TaskEditorScreen(env, model, events, id, onClose = { editId = null }) }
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
