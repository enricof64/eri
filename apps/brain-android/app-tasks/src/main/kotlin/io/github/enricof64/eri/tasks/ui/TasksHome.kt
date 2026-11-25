package io.github.enricof64.eri.tasks.ui

import io.github.enricof64.eri.tasks.screens.PlanCard
import io.github.enricof64.eri.tasks.screens.QuickAddBar
import io.github.enricof64.eri.tasks.screens.homeBanner
import io.github.enricof64.eri.tasks.screens.homeQuickTarget
import io.github.enricof64.eri.tasks.screens.homeSubtitle
import io.github.enricof64.eri.tasks.screens.homeSyncLine
import io.github.enricof64.eri.tasks.screens.homeTitle
import io.github.enricof64.eri.tasks.screens.QuickTarget
import io.github.enricof64.eri.tasks.screens.ShowDoneButton
import io.github.enricof64.eri.tasks.screens.SyncDot
import io.github.enricof64.eri.tasks.screens.TaskListActions
import io.github.enricof64.eri.tasks.screens.TaskListScreen
import io.github.enricof64.eri.tasks.screens.TaskSheet
import io.github.enricof64.eri.tasks.screens.TasksDrawer
import io.github.enricof64.eri.tasks.domain.TaskBoard
import kotlinx.datetime.TimeZone
import io.github.enricof64.eri.tasks.screens.listDot
import io.github.enricof64.eri.tasks.screens.PlanPhase
import io.github.enricof64.eri.tasks.screens.PlanState
import android.text.format.DateUtils
import androidx.activity.compose.BackHandler
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyListScope
import androidx.compose.material3.DrawerValue
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.ModalDrawerSheet
import androidx.compose.material3.ModalNavigationDrawer
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.SnackbarResult
import androidx.compose.material3.rememberDrawerState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.RectangleShape
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.pluralStringResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.LifecycleResumeEffect
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import io.github.enricof64.eri.shared.profile.Profile
import io.github.enricof64.eri.tasks.BuildConfig
import io.github.enricof64.eri.tasks.R
import io.github.enricof64.eri.tasks.TasksContainer
import io.github.enricof64.eri.tasks.data.LocalList
import io.github.enricof64.eri.tasks.data.LocalTask
import io.github.enricof64.eri.tasks.data.PlanItem
import io.github.enricof64.eri.tasks.domain.NaturalQuickAdd
import io.github.enricof64.eri.tasks.screens.DeleteListDialog
import io.github.enricof64.eri.tasks.screens.EditListDialog
import io.github.enricof64.eri.tasks.screens.NewListDialog
import io.github.enricof64.eri.tasks.screens.ShoppingScreen
import io.github.enricof64.eri.tasks.screens.WorkListScreen
import io.github.enricof64.eri.tasks.domain.ParsedQuickAdd
import io.github.enricof64.eri.tasks.domain.BoardRow
import io.github.enricof64.eri.tasks.domain.BoardView
import io.github.enricof64.eri.shared.assist.voice.DictationError
import io.github.enricof64.eri.shared.assist.voice.DictationPhase
import io.github.enricof64.eri.tasks.eri.Voice
import io.github.enricof64.eri.tasks.eri.VoiceRoute
import io.github.enricof64.eri.tasks.eri.rememberTaskDictation
import io.github.enricof64.eri.tasks.push.TaskLink
import io.github.enricof64.eri.tasks.sync.SyncStatus
import io.github.enricof64.eri.ui.account.AccountViewModel
import io.github.enricof64.eri.ui.account.WithTokenBanner
import io.github.enricof64.eri.ui.components.OrbMode
import io.github.enricof64.eri.ui.components.rememberWithMic
import io.github.enricof64.eri.ui.theme.BrainTheme
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.launch
import java.time.LocalDate
import java.time.format.DateTimeFormatter
import java.util.Locale
import java.util.UUID

/**
 * The app once a profile exists: drawer (smart views, lists, labels), the
 * task list with swipe and drag, the quick-add bar, the editor — side by
 * side on a wide screen (unfolded foldable), one at a time on a phone.
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun TasksHome(
    app: TasksContainer,
    profile: Profile,
    vm: TasksViewModel,
    account: AccountViewModel,
    assistantName: String,
    openTask: StateFlow<String?>,
    onOpenTaskHandled: () -> Unit,
    openLink: StateFlow<String?>,
    onOpenLinkHandled: () -> Unit,
    quickRequests: StateFlow<String?>,
    onQuickHandled: () -> Unit,
) {
    val ui by vm.ui.collectAsStateWithLifecycle()
    val tasks = remember(profile.id) { app.tasksFor(profile.id) }
    val status by tasks.sync.status.collectAsStateWithLifecycle()
    val online by app.reachability.onlineFlow.collectAsStateWithLifecycle()
    var selected by rememberSaveable(profile.id) { mutableStateOf<String?>(null) }
    var settings by rememberSaveable { mutableStateOf(false) }
    var shopping by rememberSaveable(profile.id) { mutableStateOf(false) }
    // SPEC §79: «Lavoro: assegnati a me», read when the app comes forward (never stored)
    var workOpen by rememberSaveable(profile.id) { mutableStateOf(false) }
    var work by remember(profile.id) { mutableStateOf<io.github.enricof64.eri.tasks.data.WorkTasks?>(null) }
    var workError by remember(profile.id) { mutableStateOf<String?>(null) }
    var newList by rememberSaveable { mutableStateOf(false) }
    var editing by remember { mutableStateOf<LocalList?>(null) }
    var deleting by remember { mutableStateOf<LocalList?>(null) }
    var searching by rememberSaveable { mutableStateOf(false) }
    var searchText by rememberSaveable { mutableStateOf("") }
    /** The task in the detail sheet (phone). */
    var sheet by rememberSaveable(profile.id) { mutableStateOf<String?>(null) }
    var shopText by rememberSaveable { mutableStateOf("") }
    val drawer = rememberDrawerState(DrawerValue.Closed)
    val scope = rememberCoroutineScope()
    val snackbar = remember { SnackbarHostState() }
    val ctx = LocalContext.current
    // the server API for the list dialogs (shared screens)
    val listApi = app.screenApi
    val quickFocus = remember { FocusRequester() }
    // «🛒 Spesa» (§36.10): the Mealie shopping list, only for people with their own Mealie connector
    val shop = viewModel(key = "shop-${profile.id}") {
        ShoppingViewModel(tasks.store, remote = { app.apiFor(profile.id) }, newId = { UUID.randomUUID().toString() })
    }
    val shopUi by shop.ui.collectAsStateWithLifecycle()
    LaunchedEffect(profile.id, online) { if (online) shop.checkAvailable() }
    // the «Oggi» widget shows what is left to buy
    LaunchedEffect(shopUi.toBuy, shopUi.available) { app.afterChange() }

    // Sync when the app comes forward, then every 30 s while it stays there:
    // what ERI's agents (or another phone) add shows up without pulling.
    LifecycleResumeEffect(profile.id, online) {
        if (online) scope.launch {
            runCatching { app.api()?.work() }
                .onSuccess { w -> work = w; workError = null; if (!io.github.enricof64.eri.tasks.data.WorkTaskRules.inDrawer(w)) workOpen = false }
                .onFailure { e -> workError = e.message }
        }
        onPauseOrDispose { }
    }
    LifecycleResumeEffect(profile.id) {
        val job = scope.launch {
            vm.tick()
            while (true) {
                tasks.sync.syncNow()
                delay(30_000)
            }
        }
        onPauseOrDispose { job.cancel() }
    }
    LaunchedEffect(Unit) {
        openTask.collect { id -> if (id != null) { shopping = false; sheet = id; onOpenTaskHandled() } }
    }
    // a shared-list notification: its list (by key, the same for every member), and the task if one
    LaunchedEffect(Unit) {
        openLink.collect { link ->
            if (link == null) return@collect
            val target = TaskLink.parse(link)
            if (target != null) {
                var (listId, localId) = target.resolve(tasks.store.lists(), tasks.store.all())
                if (listId == null || (target.taskUid != null && localId == null)) {
                    // the change may not be on the phone yet
                    runCatching { tasks.sync.syncNow(force = true) }
                    target.resolve(tasks.store.lists(), tasks.store.all()).let { listId = it.first; localId = it.second }
                }
                listId?.let { settings = false; searching = false; shopping = false; vm.show(BoardView.InList(it)) }
                localId?.let { sheet = it }
            }
            onOpenLinkHandled()
        }
    }
    LaunchedEffect(Unit) {
        quickRequests.collect { text ->
            if (text != null) {
                shopping = false
                vm.onQuickText(text)
                runCatching { quickFocus.requestFocus() }
                onQuickHandled()
            }
        }
    }
    val addedText = stringResource(R.string.quick_added)
    val addedIn = stringResource(R.string.quick_added_in)
    val deletedText = stringResource(R.string.deleted)
    val undoText = stringResource(R.string.undo)
    val noList = stringResource(R.string.no_list)
    val splitNone = stringResource(R.string.split_none)
    val splitOffline = stringResource(R.string.split_failed_offline)
    val splitFailed = stringResource(R.string.split_failed)
    LaunchedEffect(vm) {
        vm.events.collect { e ->
            when (e) {
                is TasksEvent.Added -> snackbar.showSnackbar(if (e.listName != null) addedIn.format(e.title, e.listName) else addedText.format(e.title))
                is TasksEvent.Deleted -> if (snackbar.showSnackbar(deletedText, undoText) == SnackbarResult.ActionPerformed) vm.undoDelete(e.task)
                TasksEvent.NoList -> snackbar.showSnackbar(noList)
                is TasksEvent.Split -> snackbar.showSnackbar(
                    if (e.count == 0) splitNone else ctx.resources.getQuantityString(R.plurals.split_added, e.count, e.count))
                is TasksEvent.SplitFailed -> snackbar.showSnackbar(if (e.code == "network") splitOffline else splitFailed)
            }
        }
    }

    if (settings) {
        BackHandler { settings = false }
        SettingsScreen(app, profile, vm, account, tasks.sync, status, online) { settings = false }
        return
    }

    val c = BrainTheme.colors
    val voiceUnavailable = stringResource(R.string.voice_unavailable)
    val micDenied = stringResource(R.string.mic_denied)
    val dictNoSpeech = stringResource(R.string.dictation_no_speech)
    val dictMic = stringResource(R.string.mic_unavailable)
    val dictFailed = stringResource(R.string.dictation_failed)
    // dictation into the line with ERI's OWN speech-to-text (SPEC 445): local recording, transcribed by the
    // server (whisper), so the parse chips show what was heard. Never the phone's recogniser (Google).
    val dictation = rememberTaskDictation(app) { heard ->
        if (heard.isNotBlank()) { if (shopping) shopText = heard else vm.onQuickText(heard) }
    }
    val dictState by dictation.state.collectAsStateWithLifecycle()
    val orbMode = when (dictState.phase) {
        DictationPhase.RECORDING -> OrbMode.LISTENING
        DictationPhase.TRANSCRIBING -> OrbMode.THINKING
        DictationPhase.IDLE -> if (dictState.error != null) OrbMode.ERROR else OrbMode.IDLE
    }
    LaunchedEffect(dictState.error) {
        val msg = when (dictState.error) {
            null -> return@LaunchedEffect
            DictationError.NO_SPEECH -> dictNoSpeech
            DictationError.MIC -> dictMic
            DictationError.OFFLINE -> voiceUnavailable
            DictationError.FAILED -> dictFailed
        }
        android.widget.Toast.makeText(ctx, msg, android.widget.Toast.LENGTH_LONG).show()
        dictation.clearError()
    }
    val withMic = rememberWithMic { android.widget.Toast.makeText(ctx, micDenied, android.widget.Toast.LENGTH_LONG).show() }
    val pill = { Voice.pillIntent(ctx, BuildConfig.SECOND_BRAIN_PACKAGE) }
    val dictate: () -> Unit = {
        val p = pill()
        when (Voice.route(recording = dictState.phase == DictationPhase.RECORDING, online = online, pillAvailable = p != null)) {
            VoiceRoute.TOGGLE -> withMic { dictation.toggle() }
            // offline: ERI Brain's pill, which has the on-device STT
            VoiceRoute.PILL -> p?.let { ctx.startActivity(it) }
            VoiceRoute.UNAVAILABLE -> android.widget.Toast.makeText(ctx, voiceUnavailable, android.widget.Toast.LENGTH_LONG).show()
        }
    }
    // long press on the orb: ERI's voice pill (Second Brain), which adds the task itself
    val pillLong: (() -> Unit)? = pill()?.let { { runCatching { ctx.startActivity(it) }; Unit } }

    val syncLine = homeSyncLine(status, online, ui.backend) { last ->
        DateUtils.getRelativeTimeSpanString(last, System.currentTimeMillis(), DateUtils.MINUTE_IN_MILLIS, DateUtils.FORMAT_ABBREV_RELATIVE).toString()
    }
    val syncDot = when {
        status.error != null && status.error != "network" -> SyncDot.ERROR
        !online || status.offline -> SyncDot.OFFLINE
        else -> SyncDot.OK
    }
    ModalNavigationDrawer(
        drawerState = drawer,
        scrimColor = Color.Black.copy(alpha = 0.45f),
        drawerContent = {
            ModalDrawerSheet(drawerContainerColor = c.bg, drawerContentColor = c.t1, drawerShape = RectangleShape,
                windowInsets = WindowInsets(0), modifier = Modifier.width(296.dp)) {
                TasksDrawer(ui, stringResource(R.string.app_name), shopUi.available == true, shopUi.toBuy, shopping, online,
                    syncLine, syncDot,
                    onPick = { v -> vm.show(v); searching = false; shopping = false; workOpen = false; scope.launch { drawer.close() } },
                    onShopping = { shopping = true; workOpen = false; searching = false; scope.launch { drawer.close() } },
                    onNewList = { newList = true },
                    onEdit = { editing = it },
                    onDelete = { deleting = it },
                    onSettings = { settings = true; scope.launch { drawer.close() } },
                    workCount = work?.takeIf(io.github.enricof64.eri.tasks.data.WorkTaskRules::inDrawer)?.items?.size,
                    work = workOpen,
                    onWork = { workOpen = true; shopping = false; searching = false; scope.launch { drawer.close() } })
            }
        },
    ) {
        if (workOpen) {
            BackHandler { workOpen = false }
            WithTokenBanner(account) {
                androidx.compose.runtime.CompositionLocalProvider(androidx.compose.ui.platform.LocalUriHandler provides rememberSecondBrainUriHandler()) {
                    WorkListScreen(work, workError, onMenu = { scope.launch { drawer.open() } }, errorColor = c.t2)
                }
            }
            return@ModalNavigationDrawer
        }
        if (shopping) {
            BackHandler { shopping = false }
            WithTokenBanner(account) {
                Box(Modifier.fillMaxSize().background(c.bg)) {
                    ShoppingScreen(shop, online, onMenu = { scope.launch { drawer.open() } })
                    QuickAddBar(
                        text = shopText, quick = null, target = null, placeholder = stringResource(R.string.shopping_add_hint),
                        orbMode = orbMode, onText = { shopText = it.take(200) },
                        onSubmit = { if (shopText.isNotBlank()) { shop.add(shopText); shopText = "" } },
                        onDictate = dictate, onDictateLong = null, modifier = Modifier.align(Alignment.BottomCenter),
                    )
                }
            }
            return@ModalNavigationDrawer
        }
        WithTokenBanner(account) {
            BoxWithConstraints(Modifier.fillMaxSize().background(c.bg)) {
                val fullWidth = maxWidth
                val wide = fullWidth >= 720.dp
                val sel = selected
                Row(Modifier.fillMaxSize()) {
                    if (!wide && sel != null) {
                        BackHandler { selected = null }
                        TaskEditor(app, vm, sel, assistantName, online, onClose = { selected = null })
                        return@Row
                    }
                    Box(if (wide) Modifier.width(fullWidth * 0.45f).fillMaxHeight() else Modifier.fillMaxSize()) {
                        val (done, total) = ui.progress
                        TaskListScreen(
                            ui = ui,
                            title = homeTitle(ui),
                            subtitle = homeSubtitle(ui),
                            progress = if (ui.view == BoardView.Today && total > 0) done.toFloat() / total else null,
                            banner = homeBanner(status, online),
                            searching = searching,
                            searchText = searchText,
                            onSearchText = { searchText = it; vm.show(BoardView.Search(it)) },
                            onSearch = { on -> searching = on; if (!on) { searchText = ""; vm.show(BoardView.Today) } },
                            onMenu = { scope.launch { drawer.open() } },
                            actions = TaskListActions(
                                onOpen = { t -> if (wide) selected = t.localId else sheet = t.localId },
                                onToggle = vm::toggleDone,
                                onSnooze = { vm.snooze(it) },
                                onDropped = vm::dropped,
                            ),
                            topActions = { if (ui.view is BoardView.InList) ShowDoneButton(ui.showDone) { vm.setShowDone(!ui.showDone) } },
                            header = planHeader(ui, searching, assistantName, vm) { item ->
                                scope.launch { vm.taskByRef(item.ref, item.id)?.let { t -> if (wide) selected = t.localId else sheet = t.localId } }
                            },
                        )
                        val q = ui.quick
                        QuickAddBar(
                            text = ui.quickText, quick = q, target = homeQuickTarget(ui, q),
                            placeholder = stringResource(R.string.quick_hint), orbMode = orbMode,
                            onText = vm::onQuickText, onSubmit = { vm.submitQuick() },
                            onDictate = dictate, onDictateLong = pillLong, focus = quickFocus,
                            modifier = Modifier.align(Alignment.BottomCenter),
                        )
                        SnackbarHost(snackbar, Modifier.align(Alignment.BottomCenter).navigationBarsPadding().imePadding().padding(bottom = 96.dp))
                    }
                    if (wide) {
                        Box(Modifier.fillMaxHeight().width(1.dp).background(c.line))
                        Box(Modifier.fillMaxHeight().weight(1f)) {
                            if (sel != null) TaskEditor(app, vm, sel, assistantName, online, onClose = { selected = null })
                        }
                    }
                }
            }
        }
    }

    sheet?.let { id ->
        TaskSheetHost(vm, ui, id, onDismiss = { sheet = null }, onEdit = { sheet = null; selected = id })
    }

    if (newList) NewListDialog(listApi) { made, id ->
        newList = false
        if (made) scope.launch {
            runCatching { tasks.sync.syncNow(force = true) }
            if (id != null) { shopping = false; searching = false; vm.show(BoardView.InList(id)); drawer.close() }
        }
    }
    editing?.let { l ->
        EditListDialog(listApi, l) { changed ->
            editing = null
            if (changed) scope.launch { runCatching { tasks.sync.syncNow(force = true) } }
        }
    }
    deleting?.let { l ->
        DeleteListDialog(listApi, l, ui.counts["list:" + l.id] ?: 0) { deleted ->
            deleting = null
            if (deleted) scope.launch {
                if (ui.view == BoardView.InList(l.id)) vm.show(BoardView.Today)
                runCatching { tasks.sync.syncNow(force = true) }
            }
        }
    }
}

/** «Piano di oggi» above the groups of Oggi (SPEC §44); none while searching, dismissed or with nothing to plan. */
private fun planHeader(ui: TasksUi, searching: Boolean, assistantName: String, vm: TasksViewModel,
                       onOpen: (PlanItem) -> Unit): (LazyListScope.() -> Unit)? {
    val overdue = ui.counts["overdue"] ?: 0
    val today = (ui.counts["today"] ?: 0) - overdue
    val p = ui.plan
    if (ui.view != BoardView.Today || searching || p.hidden || (overdue + today == 0 && p.phase == PlanPhase.IDLE)) return null
    return {
        item(key = "plan") {
            PlanCard(p, overdue, today, assistantName, onPlan = vm::makePlan, onHide = vm::hidePlan, onOpen = onOpen)
        }
    }
}

/** The detail sheet of a task, following the store (sync, notification buttons). */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun TaskSheetHost(vm: TasksViewModel, ui: TasksUi, localId: String, onDismiss: () -> Unit, onEdit: () -> Unit) {
    var task by remember(localId) { mutableStateOf<LocalTask?>(null) }
    var subs by remember(localId) { mutableStateOf<List<LocalTask>>(emptyList()) }
    var loaded by remember(localId) { mutableStateOf(false) }
    LaunchedEffect(localId, ui.rows, ui.counts) {
        task = vm.task(localId)
        subs = task?.let { vm.subtasks(it.uid) }.orEmpty()
        loaded = true
    }
    val t = task
    if (t == null || t.deleted) {
        if (loaded) LaunchedEffect(Unit) { onDismiss() }
        return
    }
    val zone = TimeZone.currentSystemDefault()
    val now = kotlin.time.Clock.System.now()
    TaskSheet(
        task = t, subs = subs, list = ui.lists.firstOrNull { it.id == t.listId }, me = ui.me,
        today = TaskBoard.today(now, zone), zone = zone, lateDays = TaskBoard.lateDays(t, now, zone),
        onDismiss = onDismiss, onToggle = vm::toggleDone, onAddSub = { vm.addSubtask(t, it) },
        onSnooze = { vm.snooze(t); onDismiss() }, onEdit = onEdit,
        splitting = ui.splitting == t.localId, onSplit = { vm.split(t) },
    )
}
