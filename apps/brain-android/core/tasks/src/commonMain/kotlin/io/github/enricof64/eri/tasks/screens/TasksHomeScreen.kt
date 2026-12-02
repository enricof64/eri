// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.tasks.screens

import io.github.enricof64.eri.ui.components.HideKeyboardWhenDrawerOpens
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
import androidx.compose.runtime.CompositionLocalProvider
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
import androidx.compose.ui.platform.LocalUriHandler
import androidx.compose.ui.platform.UriHandler
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.LifecycleResumeEffect
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.enricof64.eri.tasks.data.LocalList
import io.github.enricof64.eri.tasks.data.LocalTask
import io.github.enricof64.eri.tasks.data.PlanItem
import io.github.enricof64.eri.tasks.data.TaskStore
import io.github.enricof64.eri.tasks.data.TasksApi
import io.github.enricof64.eri.tasks.data.WorkTaskRules
import io.github.enricof64.eri.tasks.data.WorkTasks
import io.github.enricof64.eri.tasks.domain.BoardView
import io.github.enricof64.eri.tasks.domain.TaskBoard
import io.github.enricof64.eri.tasks.push.CheckinLink
import io.github.enricof64.eri.tasks.push.TaskLink
import io.github.enricof64.eri.tasks.resources.Res
import io.github.enricof64.eri.tasks.resources.deleted
import io.github.enricof64.eri.tasks.resources.done_msg
import io.github.enricof64.eri.tasks.resources.snoozed_msg
import io.github.enricof64.eri.tasks.resources.no_list
import io.github.enricof64.eri.tasks.resources.quick_added
import io.github.enricof64.eri.tasks.resources.quick_added_in
import io.github.enricof64.eri.tasks.resources.shopping_add_hint
import io.github.enricof64.eri.tasks.resources.split_added
import io.github.enricof64.eri.tasks.resources.split_failed
import io.github.enricof64.eri.tasks.resources.split_failed_offline
import io.github.enricof64.eri.tasks.resources.split_none
import io.github.enricof64.eri.tasks.resources.undo
import io.github.enricof64.eri.tasks.sync.SyncStatus
import io.github.enricof64.eri.tasks.ui.ItemsViewModel
import io.github.enricof64.eri.tasks.ui.ShoppingViewModel
import io.github.enricof64.eri.tasks.ui.TasksDev
import io.github.enricof64.eri.tasks.ui.TasksEvent
import io.github.enricof64.eri.tasks.ui.TasksUi
import io.github.enricof64.eri.tasks.ui.TasksViewModel
import io.github.enricof64.eri.ui.components.OrbMode
import io.github.enricof64.eri.ui.theme.BrainTheme
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.launch
import kotlinx.datetime.TimeZone
import org.jetbrains.compose.resources.getPluralString
import org.jetbrains.compose.resources.getString
import org.jetbrains.compose.resources.stringResource

/** The voice of the quick-add orb, built by the phone: what the orb shows, a tap, a long press (null = none). */
class TasksHomeVoice(val orbMode: OrbMode, val dictate: () -> Unit, val dictateLong: (() -> Unit)?)

/**
 * What the phone gives [TasksHomeScreen] besides the data: the back button, the banner of an expired token, the way links of
 * the Work list open, the dictation (its permissions, its offline pill), and the two screens it opens in place of the list:
 * the editor of a task and the settings, which are the phone's to host (permissions, Ask ERI, account).
 */
class TasksHomeSlots(
    val backHandler: @Composable (onBack: () -> Unit) -> Unit,
    val withBanner: @Composable (content: @Composable () -> Unit) -> Unit,
    val uriHandler: @Composable () -> UriHandler,
    /** [online], and what to do with a heard text (the quick-add line, or the shopping line). */
    val voice: @Composable (online: Boolean, onHeard: (String) -> Unit) -> TasksHomeVoice,
    val editor: @Composable (localId: String, onClose: () -> Unit) -> Unit,
    val settings: @Composable (onBack: () -> Unit) -> Unit,
)

/**
 * The tasks screen once a profile exists (Android's home, SPEC 517): the drawer (smart views, lists, labels, Work, Shopping),
 * the task list with swipe and drag, the quick-add bar, the detail sheet and the editor, side by side on a wide screen (an
 * unfolded foldable) and one at a time on a phone; the list dialogs; the deep links of notifications and the widget. Stateless
 * towards the platform: everything the phone decides comes in as a parameter or in [slots].
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun TasksHomeScreen(
    profileKey: String,
    store: TaskStore,
    vm: TasksViewModel,
    shop: ShoppingViewModel,
    syncStatus: StateFlow<SyncStatus>,
    syncNow: suspend (force: Boolean) -> Unit,
    onlineFlow: StateFlow<Boolean>,
    /** The server API for «Work» (null = not signed in). */
    api: suspend () -> TasksApi?,
    /** The server API of the list dialogs (throws an «offline» error when there is none). */
    listApi: suspend () -> TasksApi,
    /** Something changed in the store: alarms and the widget follow. */
    afterChange: () -> Unit,
    appName: String,
    assistantName: String,
    relativeAgo: (Long) -> String,
    openTask: StateFlow<String?>,
    onOpenTaskHandled: () -> Unit,
    openLink: StateFlow<String?>,
    onOpenLinkHandled: () -> Unit,
    quickRequests: StateFlow<String?>,
    onQuickHandled: () -> Unit,
    slots: TasksHomeSlots,
    /** DEBUG SEAM (the iOS dev build): a state to open in; null in a normal run. The view and the draft are the caller's (`vm`). */
    dev: TasksDev? = null,
    /** «All»: the tasks and the tickets in one list. Null = the entry is not offered. */
    items: ItemsViewModel? = null,
) {
    val ui by vm.ui.collectAsStateWithLifecycle()
    val status by syncStatus.collectAsStateWithLifecycle()
    val online by onlineFlow.collectAsStateWithLifecycle()
    var selected by rememberSaveable(profileKey) { mutableStateOf<String?>(null) }
    var settings by rememberSaveable { mutableStateOf(dev?.settings == true) }
    var shopping by rememberSaveable(profileKey) { mutableStateOf(false) }
    // SPEC §79: «Lavoro: assegnati a me», read when the app comes forward (never stored)
    var workOpen by rememberSaveable(profileKey) { mutableStateOf(false) }
    // «All»: tasks (the phone's copy) and tickets (the server, last answer kept) in one filtered list
    var itemsOpen by rememberSaveable(profileKey) { mutableStateOf(false) }
    var work by remember(profileKey) { mutableStateOf<WorkTasks?>(null) }
    // SPEC §778.5: «Progetti» — work projects that open as an editable board (a project's id; null = the lists)
    var projects by remember(profileKey) { mutableStateOf<io.github.enricof64.eri.tasks.data.WorkProjects?>(null) }
    var projectOpen by rememberSaveable(profileKey) { mutableStateOf<String?>(null) }
    var boardApi by remember(profileKey) { mutableStateOf<io.github.enricof64.eri.tasks.data.TasksApi?>(null) }
    var workError by remember(profileKey) { mutableStateOf<String?>(null) }
    var newList by rememberSaveable { mutableStateOf(false) }
    var editing by remember { mutableStateOf<LocalList?>(null) }
    var deleting by remember { mutableStateOf<LocalList?>(null) }
    var searching by rememberSaveable { mutableStateOf(dev?.search != null) }
    var searchText by rememberSaveable { mutableStateOf(dev?.search.orEmpty()) }
    /** The task in the detail sheet (phone). */
    var sheet by rememberSaveable(profileKey) { mutableStateOf<String?>(null) }
    // SPEC §792: the card of a check-in whose notification was tapped
    var checkinId by rememberSaveable(profileKey) { mutableStateOf<String?>(null) }
    var shopText by rememberSaveable { mutableStateOf("") }
    val drawer = rememberDrawerState(if (dev?.drawer == true) DrawerValue.Open else DrawerValue.Closed)
    HideKeyboardWhenDrawerOpens(drawer)
    val scope = rememberCoroutineScope()
    val snackbar = remember { SnackbarHostState() }
    val quickFocus = remember { FocusRequester() }
    // «🛒 Spesa» (§36.10): the Mealie shopping list, only for people with their own Mealie connector
    val shopUi by shop.ui.collectAsStateWithLifecycle()
    LaunchedEffect(profileKey, online) { if (online) shop.checkAvailable() }
    // the «Oggi» widget shows what is left to buy
    LaunchedEffect(shopUi.toBuy, shopUi.available) { afterChange() }

    // Sync when the app comes forward, then every 30 s while it stays there:
    // what ERI's agents (or another phone) add shows up without pulling.
    LifecycleResumeEffect(profileKey, online) {
        if (online) items?.refreshProjects()          // the project field of a task and the filter know the names offline too
        if (online) scope.launch {
            runCatching { api()?.work() }
                .onSuccess { w -> work = w; workError = null; if (!WorkTaskRules.inDrawer(w)) workOpen = false }
                .onFailure { e -> workError = e.message }
            runCatching { api()?.also { boardApi = it }?.workProjects() }.onSuccess { p ->
                projects = p
                if (!WorkTaskRules.projectsInDrawer(p) || p?.projects?.none { it.id == projectOpen } == true) projectOpen = null
            }
        }
        onPauseOrDispose { }
    }
    LifecycleResumeEffect(profileKey) {
        val job = scope.launch {
            vm.tick()
            while (true) {
                syncNow(false)
                delay(30_000)
            }
        }
        onPauseOrDispose { job.cancel() }
    }
    LaunchedEffect(dev) {
        if (dev == null) return@LaunchedEffect
        dev.search?.let { vm.show(BoardView.Search(it)) }
        dev.draft?.let { vm.onQuickText(it) }
        val title = dev.open ?: return@LaunchedEffect
        delay(400)
        val id = store.all().firstOrNull { !it.deleted && it.fields.title == title }?.localId
        if (dev.editor) selected = id else sheet = id
    }
    // opening «All» reads the tickets; offline it shows the last ones, marked
    LaunchedEffect(itemsOpen, online) { if (itemsOpen) items?.refresh() }
    LaunchedEffect(Unit) {
        openTask.collect { id -> if (id != null) { shopping = false; settings = false; workOpen = false; itemsOpen = false; sheet = id; onOpenTaskHandled() } }
    }
    // a shared-list notification: its list (by key, the same for every member), and the task if one
    LaunchedEffect(Unit) {
        openLink.collect { link ->
            if (link == null) return@collect
            CheckinLink.parse(link)?.let { checkinId = it; onOpenLinkHandled(); return@collect }
            val target = TaskLink.parse(link)
            if (target != null) {
                var (listId, localId) = target.resolve(store.lists(), store.all())
                if (listId == null || (target.taskUid != null && localId == null)) {
                    // the change may not be on the phone yet
                    runCatching { syncNow(true) }
                    target.resolve(store.lists(), store.all()).let { listId = it.first; localId = it.second }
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
    LaunchedEffect(vm) {
        vm.events.collect { e ->
            when (e) {
                is TasksEvent.Added -> snackbar.showSnackbar(
                    if (e.listName != null) getString(Res.string.quick_added_in, e.title, e.listName) else getString(Res.string.quick_added, e.title))
                is TasksEvent.Deleted -> if (snackbar.showSnackbar(getString(Res.string.deleted), getString(Res.string.undo)) == SnackbarResult.ActionPerformed) vm.undoDelete(e.task)
                TasksEvent.NoList -> snackbar.showSnackbar(getString(Res.string.no_list))
                is TasksEvent.Split -> snackbar.showSnackbar(
                    if (e.count == 0) getString(Res.string.split_none) else getPluralString(Res.plurals.split_added, e.count, e.count))
                is TasksEvent.Changed -> if (snackbar.showSnackbar(getString(if (e.snoozed) Res.string.snoozed_msg else Res.string.done_msg), getString(Res.string.undo)) == SnackbarResult.ActionPerformed) vm.undoChange(e.before)
                is TasksEvent.SplitFailed -> snackbar.showSnackbar(
                    if (e.code == "network") getString(Res.string.split_failed_offline) else getString(Res.string.split_failed))
            }
        }
    }

    if (settings) {
        slots.backHandler { settings = false }
        slots.settings { settings = false }
        return
    }

    val c = BrainTheme.colors
    // dictation into the line: the phone's, heard text goes to the shopping line when that is open
    val voice = slots.voice(online) { heard ->
        if (heard.isNotBlank()) { if (shopping) shopText = heard else vm.onQuickText(heard) }
    }
    val syncLine = homeSyncLine(status, online, ui.backend, relativeAgo)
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
                TasksDrawer(ui, appName, shopUi.available == true, shopUi.toBuy, shopping, online,
                    syncLine, syncDot,
                    onPick = { v -> vm.show(v); searching = false; shopping = false; workOpen = false; itemsOpen = false; projectOpen = null; scope.launch { drawer.close() } },
                    onShopping = { shopping = true; workOpen = false; itemsOpen = false; projectOpen = null; searching = false; scope.launch { drawer.close() } },
                    onNewList = { newList = true },
                    onEdit = { editing = it },
                    onDelete = { deleting = it },
                    onSettings = { settings = true; scope.launch { drawer.close() } },
                    workCount = work?.takeIf(WorkTaskRules::inDrawer)?.items?.size,
                    work = workOpen,
                    onWork = { workOpen = true; shopping = false; itemsOpen = false; projectOpen = null; searching = false; scope.launch { drawer.close() } },
                    projects = projects?.takeIf(WorkTaskRules::projectsInDrawer)?.projects.orEmpty(),
                    openProject = projectOpen,
                    onProject = { p -> projectOpen = p.id; workOpen = false; itemsOpen = false; shopping = false; searching = false; scope.launch { drawer.close() } },
                    itemsOpen = itemsOpen,
                    onItems = items?.let { { itemsOpen = true; workOpen = false; shopping = false; projectOpen = null; searching = false; scope.launch { drawer.close() } } })
            }
        },
    ) {
        val openedProject = projects?.projects?.firstOrNull { it.id == projectOpen }
        val bApi = boardApi
        if (openedProject != null && bApi != null) {
            slots.backHandler { projectOpen = null }
            slots.withBanner {
                CompositionLocalProvider(LocalUriHandler provides slots.uriHandler()) {
                    ProjectBoardScreen(bApi, openedProject, onMenu = { scope.launch { drawer.open() } })
                }
            }
            return@ModalNavigationDrawer
        }
        if (itemsOpen && items != null) {
            val itemsUi by items.ui.collectAsStateWithLifecycle()
            slots.backHandler { itemsOpen = false }
            slots.withBanner {
                CompositionLocalProvider(LocalUriHandler provides slots.uriHandler()) {
                    ItemsScreen(
                        itemsUi, online, relativeAgo, onMenu = { scope.launch { drawer.open() } },
                        actions = ItemsActions(items::setKind, items::setProject, items::setDue, items::setWho, items::clearFilters,
                            onOpenTask = { id -> sheet = id }),
                    )
                }
            }
            return@ModalNavigationDrawer
        }
        if (workOpen) {
            slots.backHandler { workOpen = false }
            slots.withBanner {
                CompositionLocalProvider(LocalUriHandler provides slots.uriHandler()) {
                    WorkListScreen(work, workError, onMenu = { scope.launch { drawer.open() } }, errorColor = c.t2)
                }
            }
            return@ModalNavigationDrawer
        }
        if (shopping) {
            slots.backHandler { shopping = false }
            slots.withBanner {
                Box(Modifier.fillMaxSize().background(c.bg)) {
                    ShoppingScreen(shop, online, onMenu = { scope.launch { drawer.open() } })
                    QuickAddBar(
                        text = shopText, quick = null, target = null, placeholder = stringResource(Res.string.shopping_add_hint),
                        orbMode = voice.orbMode, onText = { shopText = it.take(200) },
                        onSubmit = { if (shopText.isNotBlank()) { shop.add(shopText); shopText = "" } },
                        onDictate = voice.dictate, onDictateLong = null, modifier = Modifier.align(Alignment.BottomCenter),
                    )
                }
            }
            return@ModalNavigationDrawer
        }
        slots.withBanner {
            BoxWithConstraints(Modifier.fillMaxSize().background(c.bg)) {
                val fullWidth = maxWidth
                val wide = fullWidth >= 720.dp
                val sel = selected
                Row(Modifier.fillMaxSize()) {
                    if (!wide && sel != null) {
                        slots.backHandler { selected = null }
                        slots.editor(sel) { selected = null }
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
                            placeholder = homeQuickHint(), orbMode = voice.orbMode,
                            onText = vm::onQuickText, onSubmit = { vm.submitQuick() },
                            onDictate = voice.dictate, onDictateLong = voice.dictateLong, focus = quickFocus,
                            modifier = Modifier.align(Alignment.BottomCenter),
                        )
                        SnackbarHost(snackbar, Modifier.align(Alignment.BottomCenter).navigationBarsPadding().imePadding().padding(bottom = 96.dp))
                    }
                    if (wide) {
                        Box(Modifier.fillMaxHeight().width(1.dp).background(c.line))
                        Box(Modifier.fillMaxHeight().weight(1f)) {
                            if (sel != null) slots.editor(sel) { selected = null }
                        }
                    }
                }
            }
        }
    }

    checkinId?.let { id -> CheckinCard(id, api) { checkinId = null } }
    sheet?.let { id ->
        TaskSheetHost(vm, ui, id, onDismiss = { sheet = null }, onEdit = { sheet = null; selected = id; itemsOpen = false })
    }

    if (newList) NewListDialog(listApi) { made, id ->
        newList = false
        if (made) scope.launch {
            runCatching { syncNow(true) }
            if (id != null) { shopping = false; searching = false; vm.show(BoardView.InList(id)); drawer.close() }
        }
    }
    editing?.let { l ->
        EditListDialog(listApi, l) { changed ->
            editing = null
            if (changed) scope.launch { runCatching { syncNow(true) } }
        }
    }
    deleting?.let { l ->
        DeleteListDialog(listApi, l, ui.counts["list:" + l.id] ?: 0) { deleted ->
            deleting = null
            if (deleted) scope.launch {
                if (ui.view == BoardView.InList(l.id)) vm.show(BoardView.Today)
                runCatching { syncNow(true) }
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
