// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.tasks.ui

import io.github.enricof64.eri.ui.theme.Radii
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.background
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Snackbar
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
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
import androidx.compose.ui.platform.LocalUriHandler
import androidx.compose.ui.unit.dp
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.ViewModelProvider
import androidx.lifecycle.ViewModelStore
import androidx.lifecycle.compose.LifecycleEventEffect
import androidx.lifecycle.viewmodel.initializer
import androidx.lifecycle.viewmodel.viewModelFactory
import io.github.enricof64.eri.tasks.data.DayPlan
import io.github.enricof64.eri.tasks.data.LocalTask
import io.github.enricof64.eri.tasks.data.ParsedRemote
import io.github.enricof64.eri.tasks.data.TaskStore
import io.github.enricof64.eri.tasks.data.TasksApi
import io.github.enricof64.eri.tasks.dictation.TaskDictation
import io.github.enricof64.eri.tasks.dictation.TaskDictationUi
import io.github.enricof64.eri.tasks.domain.BoardView
import io.github.enricof64.eri.tasks.domain.TaskOps
import io.github.enricof64.eri.tasks.resources.Res
import io.github.enricof64.eri.tasks.resources.app_title
import io.github.enricof64.eri.tasks.resources.assistant_fallback_name
import io.github.enricof64.eri.tasks.resources.dictation_failed
import io.github.enricof64.eri.tasks.resources.dictation_no_speech
import io.github.enricof64.eri.tasks.resources.dictation_offline
import io.github.enricof64.eri.tasks.resources.mic_denied
import io.github.enricof64.eri.tasks.resources.no_profile_body
import io.github.enricof64.eri.tasks.resources.no_profile_title
import io.github.enricof64.eri.tasks.screens.RemindersCard
import io.github.enricof64.eri.tasks.screens.TaskEditorContent
import io.github.enricof64.eri.tasks.screens.TaskSettingsContent
import io.github.enricof64.eri.tasks.screens.TasksHomeScreen
import io.github.enricof64.eri.tasks.screens.TasksHomeSlots
import io.github.enricof64.eri.tasks.screens.TasksHomeVoice
import io.github.enricof64.eri.tasks.sync.SyncCoordinator
import io.github.enricof64.eri.tasks.sync.SyncStatus
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.ui.components.OrbMode
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharingStarted
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.flow.stateIn
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.withLock
import kotlinx.datetime.TimeZone
import org.jetbrains.compose.resources.getString
import org.jetbrains.compose.resources.stringResource
import kotlin.uuid.ExperimentalUuidApi
import kotlin.uuid.Uuid

/**
 * What the platform gives the tasks screens (SPEC §231, §561): the phone's store and the operations on it, the sync (null =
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
    /** `POST /v1/tasks/parse`: the server's parser for the words the phone could not place (null result = offline); null = none. */
    val parser: (suspend (text: String, lists: List<String>, labels: List<String>) -> ParsedRemote?)? = null,
    /** The server API for the list calls (new, rename, delete, share, notify), Work, Shopping and the sync status; null = no server. */
    val api: (suspend () -> TasksApi)? = null,
    /** The phone's notifications for the reminders of the tasks (SPEC §401); null = none (the dev fixture, tests). */
    val reminders: io.github.enricof64.eri.tasks.reminders.ReminderController? = null,
    /** The account card of the settings screen (who is signed in, change token, sign out); null = none. */
    val accountSection: (@Composable () -> Unit)? = null,
    /** The quick-add orb dictates with ERI's own speech-to-text (SPEC 441/445); null = the orb does nothing. */
    val dictation: io.github.enricof64.eri.tasks.dictation.TaskDictationSource? = null,
    /** SPEC §470: the titles the share extension left for this app, for the quick-add line; each leaves the inbox only after it was used (`SharedText.done`). Null = no extension. */
    val shareDrain: (suspend () -> List<io.github.enricof64.eri.shared.share.SharedText>)? = null,
    /** SPEC §471: taps on the widget: `new` (focus the quick-add line) or a task's local id (open it); each value is delivered once. Null = no widget. */
    val linkRequests: Flow<String>? = null,
    /** SPEC §561: the server is worth trying (the shared reachability rule); null = follows the sync status. */
    val online: StateFlow<Boolean>? = null,
    /** SPEC §561: «5 minutes ago» for the last sync (the phone's formatter). */
    val relativeAgo: (epochMs: Long) -> String = { "" },
    /** SPEC §561: this app's own push is on (a shared list's notifications arrive here and not in ERI Brain). */
    val pushEnabled: Boolean = false,
    /** SPEC §561: the active profile, so what the screens remember (open task, search) does not follow a profile switch. */
    val profileKey: String = "tasks",
    /** SPEC §561: ids of new things (the shopping queue). */
    @OptIn(ExperimentalUuidApi::class) val newId: () -> String = { Uuid.random().toString() },
    /** SPEC 605: the system Back key while a screen of the tasks is open (the editor, the settings, the drawer); iOS has none, Android's ERI Brain gives it. */
    val backHandler: @Composable (onBack: () -> Unit) -> Unit = { },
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

/**
 * ERI Task's screens on iOS (SPEC §561): the shared [TasksHomeScreen] of Android, with the iOS platform in [TasksEnv]: its
 * view models (cleared with the session), the sync and the reminders following the app coming forward, the taps of the
 * widget and of the reminders as the open-task / quick-add requests, the share extension's titles, and the orb's dictation.
 */
@OptIn(ExperimentalUuidApi::class)
@Composable
fun TasksApp(env: TasksEnv) {
    val store = remember(env) { ViewModelStore() }
    DisposableEffect(store) { onDispose { store.clear() } }
    val provider = remember(store) {
        ViewModelProvider.create(store, viewModelFactory {
            initializer {
                TasksViewModel(
                    env.store, env.ops, env.zone, serverParse = env.parser, initialView = BoardView.of(env.dev?.view),
                    planner = env.planner, splitter = env.splitter, undoChanges = true,
                )
            }
            initializer { ShoppingViewModel(env.store, remote = { env.api?.invoke() }, newId = env.newId) }
            initializer {
                ItemsViewModel(env.store, env.zone, env.clock,
                    tickets = { (env.api?.invoke() ?: throw BrainApiException(0, "network", "offline")).items(type = "ticket") },
                    projects = { (env.api?.invoke() ?: throw BrainApiException(0, "network", "offline")).itemProjects() })
            }
        })
    }
    val vm = remember(provider) { provider[TasksViewModel::class] }
    val shop = remember(provider) { provider[ShoppingViewModel::class] }
    val itemsVm = remember(provider) { provider[ItemsViewModel::class] }

    val syncStatus = remember(env) { env.sync?.status ?: MutableStateFlow(SyncStatus()) }
    val online = remember(env) {
        env.online ?: env.sync?.status?.map { !it.offline }?.stateIn(env.scope, SharingStarted.Eagerly, true) ?: MutableStateFlow(false)
    }
    val openTask = remember(env) { MutableStateFlow<String?>(null) }
    val openLink = remember(env) { MutableStateFlow<String?>(null) }
    val quick = remember(env) { MutableStateFlow<String?>(null) }
    // A tap on a reminder opens its task; a tap on the widget opens one, or asks to type a new one (SPEC §471)
    LaunchedEffect(env) { env.reminders?.opened?.collect { openTask.value = it } }
    LaunchedEffect(env) {
        env.linkRequests?.collect { k ->
            when {
                k == "new" -> quick.value = vm.ui.value.quickText
                k.startsWith("brain://") -> openLink.value = k       // SPEC §792: a tapped push notification (the check-in card)
                else -> openTask.value = k
            }
        }
    }
    // SPEC §470: a share from another app lands in the quick-add line (as Android's ACTION_SEND); the person confirms it
    // One share at a time, and only into an empty line: the next would otherwise replace what the person has not confirmed. A share leaves the
    // inbox once the line took it (the same moment the text becomes visible), so a kill before that loses nothing and the rest wait their turn.
    val shareLock = remember(env) { kotlinx.coroutines.sync.Mutex() }
    val inFlight = remember(env) { mutableListOf<() -> Unit>() }
    suspend fun takeShares() = shareLock.withLock {
        if (inFlight.isNotEmpty() || vm.ui.value.quickText.isNotBlank()) return@withLock
        val next = env.shareDrain?.invoke()?.firstOrNull() ?: return@withLock
        inFlight += next.done
        quick.value = next.text
    }
    LaunchedEffect(env) { runCatching { env.sync?.refresh() }; takeShares() }
    // the line was confirmed or cleared: the next waiting share may come in
    LaunchedEffect(env) { vm.ui.map { it.quickText.isBlank() }.distinctUntilChanged().collect { if (it) takeShares() } }
    // Coming back to the front: redo the notifications (the permission may have changed in the system settings) and
    // take what was shared meanwhile; the home screen itself syncs on every return.
    LifecycleEventEffect(Lifecycle.Event.ON_RESUME) {
        env.scope.launch {
            runCatching { env.reminders?.refresh() }
            takeShares()
        }
    }

    val voiceSnack = remember { SnackbarHostState() }
    val assistant = env.assistantName.ifBlank { io.github.enricof64.eri.ui.theme.LocalAssistantName.current }.ifBlank { stringResource(Res.string.assistant_fallback_name) }
    val slots = TasksHomeSlots(
        backHandler = env.backHandler,
        withBanner = { content -> content() },
        uriHandler = { LocalUriHandler.current },
        voice = { _, onHeard -> rememberTaskVoice(env, onHeard) { msg -> env.scope.launch { voiceSnack.showSnackbar(msg) } } },
        editor = { id, onClose -> TaskEditorHost(vm, id, onClose) },
        settings = { onBack -> TaskSettingsHost(env, vm, syncStatus, online, onBack) },
    )
    Box(Modifier.fillMaxSize()) {
        TasksHomeScreen(
            profileKey = env.profileKey, store = env.store, vm = vm, shop = shop,
            syncStatus = syncStatus, syncNow = { force -> env.sync?.syncNow(force); Unit },
            onlineFlow = online, api = { env.api?.invoke() }, listApi = { env.api?.invoke() ?: throw BrainApiException(0, "network", "offline") },
            afterChange = { }, appName = stringResource(Res.string.app_title), assistantName = assistant, relativeAgo = env.relativeAgo,
            openTask = openTask, onOpenTaskHandled = { openTask.value = null },
            openLink = openLink, onOpenLinkHandled = { openLink.value = null },
            quickRequests = quick, onQuickHandled = { quick.value = null; inFlight.forEach { it() }; inFlight.clear() },
            slots = slots, dev = env.dev, items = itemsVm,
        )
        val c = BrainTheme.colors
        SnackbarHost(voiceSnack, Modifier.align(Alignment.BottomCenter).navigationBarsPadding().imePadding().padding(bottom = 96.dp)) { data ->
            Snackbar(data, containerColor = c.t1, contentColor = c.bg, actionColor = c.bg, shape = RoundedCornerShape(Radii.row))
        }
    }
}

/** The orb of the quick-add line: ERI's own speech-to-text (SPEC 441/445), the audio goes to the ERI server only. Errors go to [onError]. */
@Composable
private fun rememberTaskVoice(env: TasksEnv, onHeard: (String) -> Unit, onError: (String) -> Unit): TasksHomeVoice {
    val latest by rememberUpdatedState(onHeard)
    val latestError by rememberUpdatedState(onError)
    val dictation = remember(env.dictation) {
        env.dictation?.takeIf { it.tools.canDictate }?.let { src -> TaskDictation(env.scope, src, { said -> latest(said.take(200)) }) }
    }
    DisposableEffect(dictation) { onDispose { dictation?.cancel() } }
    val st = dictation?.state?.collectAsState()?.value ?: TaskDictationUi()
    LaunchedEffect(st.error) {
        val msg = when (st.error) {
            TaskDictationUi.Error.NO_SPEECH -> getString(Res.string.dictation_no_speech)
            TaskDictationUi.Error.MIC_DENIED -> getString(Res.string.mic_denied)
            TaskDictationUi.Error.OFFLINE -> getString(Res.string.dictation_offline)
            TaskDictationUi.Error.FAILED -> getString(Res.string.dictation_failed)
            null -> return@LaunchedEffect
        }
        dictation?.clearError()
        latestError(msg)
    }
    val mode = when {
        st.phase == TaskDictationUi.Phase.RECORDING -> OrbMode.LISTENING
        st.phase == TaskDictationUi.Phase.TRANSCRIBING -> OrbMode.THINKING
        st.error != null -> OrbMode.ERROR
        else -> OrbMode.IDLE
    }
    return TasksHomeVoice(mode, dictate = { dictation?.toggle() }, dictateLong = null)
}

/** The editor of one task: follows the store (sync, a reminder's buttons) and hands the changes to the view model. */
@Composable
private fun TaskEditorHost(vm: TasksViewModel, localId: String, onClose: () -> Unit) {
    val ui by vm.ui.collectAsState()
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
        if (loaded) LaunchedEffect(t) { onClose() }
        return
    }
    TaskEditorContent(
        task = t, subs = subs, lists = ui.lists, me = ui.me, onClose = onClose, projects = ui.projects,
        onEdit = { listId, change -> vm.edit(localId, listId, change) },
        onToggle = vm::toggleDone, onDelete = { vm.delete(it) }, onAddSub = { vm.addSubtask(t, it) },
    )
}

/** Settings: the shared screen with the reminders card and the account card of the iOS app in its slots. */
@Composable
private fun TaskSettingsHost(env: TasksEnv, vm: TasksViewModel, syncStatus: StateFlow<SyncStatus>, online: StateFlow<Boolean>, onBack: () -> Unit) {
    val ui by vm.ui.collectAsState()
    val status by syncStatus.collectAsState()
    val on by online.collectAsState()
    TaskSettingsContent(
        profileKey = env.profileKey, api = { env.api?.invoke() }, refresh = { env.sync?.refresh() }, syncNow = { env.sync?.syncNow(force = true); Unit },
        status = status, online = on, lists = ui.lists, hidden = ui.hidden, me = ui.me, pushEnabled = env.pushEnabled,
        onSetHidden = vm::setHidden, onBack = onBack, relativeAgo = env.relativeAgo,
        reminders = { env.reminders?.let { RemindersCard(it) } },
        account = { env.accountSection?.invoke() },
    )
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
