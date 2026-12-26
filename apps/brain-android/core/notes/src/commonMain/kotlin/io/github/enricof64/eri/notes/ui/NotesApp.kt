// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.notes.ui

import io.github.enricof64.eri.ui.components.HideKeyboardWhenDrawerOpens
import androidx.compose.runtime.getValue
import androidx.compose.runtime.setValue
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.material.icons.outlined.Folder
import androidx.compose.material3.DrawerValue
import androidx.compose.material3.ModalNavigationDrawer
import androidx.compose.material3.rememberDrawerState
import androidx.compose.runtime.rememberCoroutineScope
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.withLock
import io.github.enricof64.eri.shared.share.consumeEach
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import io.github.enricof64.eri.ui.components.EriOrb
import io.github.enricof64.eri.ui.components.OrbMode
import io.github.enricof64.eri.ui.components.OrbStyle
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewmodel.viewModelFactory
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.unit.dp
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.ViewModelProvider
import androidx.lifecycle.ViewModelStore
import androidx.lifecycle.compose.LifecycleEventEffect
import androidx.lifecycle.viewmodel.viewModelFactory
import io.github.enricof64.eri.notes.data.LocalNote
import io.github.enricof64.eri.notes.data.NoteQuery
import io.github.enricof64.eri.notes.data.NoteStore
import io.github.enricof64.eri.notes.resources.Res
import io.github.enricof64.eri.wiki.ui.WikiSection
import io.github.enricof64.eri.wiki.wikiEnabled
import io.github.enricof64.eri.wiki.wikiEnabledCached
import io.github.enricof64.eri.notes.resources.*
import io.github.enricof64.eri.notes.sync.NotesRemote
import io.github.enricof64.eri.notes.sync.SyncCoordinator
import org.jetbrains.compose.resources.getString
import org.jetbrains.compose.resources.decodeToImageBitmap
import io.github.enricof64.eri.notes.eri.EriState
import io.github.enricof64.eri.notes.eri.NoteEri
import androidx.compose.material.icons.rounded.Image
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import kotlinx.coroutines.CoroutineScope
import org.jetbrains.compose.resources.stringResource

/**
 * What the platform gives the notes screens (SPEC §228): the phone's store, the sync (null = no server
 * yet, the notes still work), a scope that outlives the screens, the clock (epoch seconds) and the id source.
 */
class NotesEnv(
    val store: NoteStore,
    val sync: SyncCoordinator?,
    val scope: CoroutineScope,
    val clock: () -> Long,
    val newId: () -> String,
    /** DEBUG SEAM: open the note with this title (or local id) once the first sync has run. */
    val devOpen: String? = null,
    /** DEBUG SEAM: start with this text in the search box. */
    val devSearch: String? = null,
    /** DEBUG SEAM: start a new note with this text when the UI starts. */
    val devNewText: String? = null,
    /** The platform's calendar and locale (dates in the list). */
    val dates: NoteDates = UtcNoteDates,
    /** DEBUG SEAM: start with the drawer open. */
    val devDrawer: Boolean = false,
    /** Hands (title, text) to the system share sheet; null = no share button. */
    val share: ((String, String) -> Unit)? = null,
    /** DEBUG SEAM: open the note in the Preview. */
    val devPreview: Boolean = false,
    /** The notes server (trash bin); null = no trash screen. */
    val remote: NotesRemote? = null,
    val settings: NoteSettings? = null,
    /** DEBUG SEAM: start on `trash` or `settings`. */
    val devScreen: String? = null,
    /** ERI («Ask ERI» on the open note); null = no orb (no server). */
    val eri: io.github.enricof64.eri.notes.eri.EriBackend? = null,
    /** DEBUG SEAM: open the «Ask ERI» popup when a note opens. */
    val devEri: Boolean = false,
    /** What only the platform can do (photo picker, microphone); null = no such tools in the pill. */
    val tools: NoteTools? = null,
    /** The family's «can we reach the server?» rule: when it flips back to online, the notes sync again (SPEC §402). */
    val reachability: io.github.enricof64.eri.shared.net.ServerReachability? = null,
    /** The account card of the settings page (the shared one from `:core:onboarding`, which this module does not depend on); null = none. */
    val accountCard: (@Composable () -> Unit)? = null,
    /** «Remind me» (local notifications + the server's record, SPEC §410); null = no such menu item. */
    val reminders: io.github.enricof64.eri.notes.reminders.NoteReminders? = null,
    /** Notes the system asks to open (a tapped reminder): a local id or `r:<remote id>`; each value is delivered once. */
    val openRequests: kotlinx.coroutines.flow.Flow<String>? = null,
    /** DEBUG SEAM: open the «Remind me» dialog when a note opens. */
    val devRemind: Boolean = false,
    /** SPEC §470: the texts the share extension left for this app (already the note's content); each leaves the inbox only after it was used (`SharedText.done`). Null = no extension. */
    val shareDrain: (suspend () -> List<io.github.enricof64.eri.shared.share.SharedText>)? = null,
    /** What the host app adds (SPEC §623): two panes, back gesture, its settings page, dictation, drawing drafts. Null = iOS. */
    val host: NotesHost? = null,
    /** Runs after every local edit instead of the plain «sync soon» (Android also schedules the background sync). */
    val afterLocalChange: (() -> Unit)? = null,
    /** The native wiki (SPEC §806, W10): a «Wiki» row in the menu while the server has it on. Null = no such section. */
    val wiki: NotesWiki? = null,
)

/** ERI Note's screens on any platform: the list (search, folders, favorites) and the editor with its format pill. */
@Composable
fun NotesApp(env: NotesEnv) {
    val host = env.host
    var openId by rememberSaveable { mutableStateOf<String?>(null) }
    var screen by rememberSaveable { mutableStateOf(env.devScreen) }
    val onChange = remember(env) { { if (env.afterLocalChange != null) env.afterLocalChange.invoke() else env.sync?.requestSoon(); Unit } }
    var notice by remember { mutableStateOf<ConflictNotice?>(null) }
    // Sync at launch, whenever the app comes back to the foreground and when the server is back; say when a sync made conflict copies.
    NotesSyncEffects(env) { notice = it }
    LaunchedEffect(env.devOpen) {
        val want = env.devOpen ?: return@LaunchedEffect
        // the first sync fills the store: look until the note is there
        repeat(40) {
            val n = env.store.list(NoteQuery()).firstOrNull { it.title == want || it.localId == want }
            if (n != null) { openId = n.localId; return@LaunchedEffect }
            kotlinx.coroutines.delay(250)
        }
    }
    LaunchedEffect(env.openRequests) {
        env.openRequests?.collect { key ->
            // SPEC §471: the widget's «+» asks for a blank note
            if (key == "new") { openId = newNote(env, "", onChange); screen = null; return@collect }
            // a reminder carries `r:<remote id>` or `l:<local id>`; a note the sync has not brought yet is looked for a few seconds
            repeat(20) {
                val n = noteForKey(env.store.list(NoteQuery()), key)
                if (n != null) { openId = n.localId; screen = null; return@collect }
                kotlinx.coroutines.delay(250)
            }
        }
    }
    LaunchedEffect(env.devNewText) {
        val text = env.devNewText ?: return@LaunchedEffect
        openId = newNote(env, text, onChange)
    }
    // SPEC §470: what the share extension left in the App Group; looked at on opening and every time the app comes back to the front
    // The inbox is the queue: a text is removed only after its note exists. The lock keeps the first look and a resume from taking the same text twice.
    val shareLock = remember(env) { kotlinx.coroutines.sync.Mutex() }
    suspend fun takeShares() = shareLock.withLock {
        env.shareDrain?.invoke()?.consumeEach { openId = newNote(env, it, onChange); screen = null }
        Unit
    }
    LaunchedEffect(env) { takeShares() }
    LaunchedEffect(NotesWikiLink.pageId) { if (NotesWikiLink.pageId != null && env.wiki != null) { openId = null; screen = "wiki" } }
    LifecycleEventEffect(Lifecycle.Event.ON_RESUME) { env.scope.launch { takeShares() } }
    // the host keeps the person's text size in its own place: without settings of ours the scale it provided stays
    CompositionLocalProvider(LocalNoteScale provides (env.settings?.textSize?.scale ?: LocalNoteScale.current)) {
    val panes = host?.panes
    if (host != null && panes != null) {
        PanesHome(env, host, panes, openId, { openId = it }, screen, { screen = it }, onChange, notice) { notice = null }
        return@CompositionLocalProvider
    }
    Box(Modifier.fillMaxSize().background(BrainTheme.colors.bg)) {
        val id = openId
        val settings = env.settings
        val remote = env.remote
        when {
            id != null -> NoteEditorScreen(env, id, onChange = onChange, onClose = { openId = null })
            screen == "settings" && settings != null -> {
                val status = env.sync?.status?.collectAsState()?.value
                // what the server says about the notes store (linked? shared account?), asked while the settings are open
                var server by remember { mutableStateOf<io.github.enricof64.eri.shared.notes.NotesStatus?>(null) }
                LaunchedEffect(remote, status?.offline) {
                    if (status?.offline != true) server = runCatching { remote?.status() }.getOrNull()
                }
                NoteSettingsScreen(status, env.clock(), env.dates, settings,
                    onSyncNow = { env.scope.launch { env.sync?.syncNow(force = true) } }, onBack = { screen = null },
                    initiallyOpen = if (env.devScreen == "settings") "theme" else null, showEri = env.eri != null,
                    problem = SyncProblem.of(status?.error, server)?.text(), account = env.accountCard)
            }
            screen == "trash" && remote != null -> {
                val vm = rememberScreenViewModel(remote, { NotesTrashViewModel(remote, { env.sync?.syncNow(force = true); Unit }) }, NotesTrashViewModel::class)
                TrashScreen(vm, env.clock(), onBack = { screen = null })
            }
            screen == "wiki" && env.wiki != null -> NotesWikiScreen(env.wiki, null, env.tools) { screen = null }
            else -> NotesListScreen(env, onOpen = { openId = it }, onChange = onChange, onScreen = { screen = it })
        }
        notice?.let { ConflictNoticeBar(it, Modifier.align(Alignment.BottomCenter)) { notice = null } }
    }
    }
}

/**
 * The home of a host with two panes (SPEC §623, Android): the drawer wraps everything, as the app has always had it; inside it
 * the host's settings page, the trash, or the list and the editor laid out by [panes].
 */
@Composable
private fun PanesHome(
    env: NotesEnv,
    host: NotesHost,
    panes: NotesPanes,
    openId: String?,
    setOpen: (String?) -> Unit,
    screen: String?,
    setScreen: (String?) -> Unit,
    onChange: () -> Unit,
    notice: ConflictNotice?,
    dismissNotice: () -> Unit,
) {
    val vm = rememberScreenViewModel(env, { NotesListViewModel(env.store, onChange, env.clock, env.newId) }, NotesListViewModel::class, host, "list")
    val st by vm.state.collectAsState()
    val sync = env.sync?.status?.collectAsState()?.value
    val online = env.reachability?.onlineFlow?.collectAsState()?.value
    var search by remember { mutableStateOf(env.devSearch.orEmpty()) }
    LaunchedEffect(search) { vm.search(search) }
    var newFolder by remember { mutableStateOf(false) }
    val drawer = rememberDrawerState(if (env.devDrawer) DrawerValue.Open else DrawerValue.Closed)
    HideKeyboardWhenDrawerOpens(drawer)
    val scope = rememberCoroutineScope()
    val hostSettings = host.settingsScreen
    val hasSettings = hostSettings != null || env.settings != null
    host.BackHandler(enabled = screen == "settings") { setScreen(null) }
    host.BackHandler(enabled = screen == "trash") { setScreen(null) }
    host.BackHandler(enabled = screen == "wiki") { setScreen(null) }
    val wikiOn = rememberWikiOn(env.wiki)
    host.BackHandler(enabled = drawer.isOpen) { scope.launch { drawer.close() } }
    fun newNote(category: String? = null) = scope.launch { setOpen(vm.newNote(category = category)); setScreen(null) }
    ModalNavigationDrawer(
        drawerState = drawer,
        scrimColor = Color.Black.copy(alpha = 0.45f),
        drawerContent = {
            NotesDrawerContent(
                st, sync,
                onPick = { pick ->
                    when (pick) {
                        DrawerChoice.All -> vm.showFolder(null)
                        DrawerChoice.Favorites -> vm.showFavorites()
                        is DrawerChoice.Folder -> vm.showFolder(pick.path)
                        DrawerChoice.Trash -> Unit
                        DrawerChoice.Settings -> Unit
                        DrawerChoice.Wiki -> Unit
                    }
                    setScreen(when (pick) { DrawerChoice.Trash -> "trash"; DrawerChoice.Settings -> "settings"; DrawerChoice.Wiki -> "wiki"; else -> null })
                    search = ""
                    scope.launch { drawer.close() }
                },
                onNewFolder = { newFolder = true; scope.launch { drawer.close() } },
                trash = env.remote != null, settings = hasSettings, wiki = wikiOn,
                online = online ?: true, title = host.drawerTitle, orb = host.drawerOrb,
            )
        },
    ) {
        host.Wrap {
            Box(Modifier.fillMaxSize().background(BrainTheme.colors.bg)) {
                val remote = env.remote
                when {
                    screen == "settings" && hostSettings != null -> hostSettings { setScreen(null) }
                    screen == "trash" && remote != null -> {
                        val trash = rememberScreenViewModel(remote, { NotesTrashViewModel(remote, { env.sync?.syncNow(force = true); Unit }) }, NotesTrashViewModel::class, host, "trash")
                        TrashScreen(trash, env.clock(), onBack = { setScreen(null) })
                    }
                    screen == "wiki" && env.wiki != null -> NotesWikiScreen(env.wiki, host, env.tools) { setScreen(null) }
                    else -> panes.Layout(
                        openId = openId,
                        list = { m, selected ->
                            NotesListContent(
                                state = st, status = sync, now = env.clock(), dates = env.dates,
                                onSearch = { search = it }, onOpen = { setOpen(it) }, onNew = { newNote() },
                                onMenu = { scope.launch { drawer.open() } },
                                onSettings = if (hasSettings) ({ setScreen("settings") }) else null,
                                modifier = m, online = online, selected = selected,
                                scrollUnderBars = host.androidLists, justNowSeconds = if (host.androidLists) 0 else 60,
                            )
                        },
                        editor = { id, m, showBack, toggle ->
                            NoteEditorScreen(env, id, onChange = onChange, onClose = { if (openId == id) setOpen(null) }, modifier = m, showBack = showBack, listToggle = toggle)
                        },
                        empty = { m -> EmptyEditor(m) },
                        onClose = { setOpen(null) },
                    )
                }
                notice?.let { host.ConflictNotice(it.count, it.at, Modifier.align(Alignment.BottomCenter), dismissNotice) }
            }
        }
    }
    if (newFolder) {
        // a folder on Nextcloud Notes is a note's category: the new folder starts with a note in it
        NewFolderDialog(onDismiss = { newFolder = false }) { path -> vm.showFolder(path); newNote(category = path) }
    }
}

/** True while the server has the wiki on for this person (last known answer first, so the row does not flicker or vanish offline). */
@Composable
private fun rememberWikiOn(wiki: NotesWiki?): Boolean {
    if (wiki == null) return false
    val host = remember(wiki) { wiki.asHost(null, null) {} }
    val on by produceState(initialValue = host.wikiEnabledCached(), wiki) { value = runCatching { host.wikiEnabled() }.getOrDefault(value) }
    return on
}

/** The wiki section inside ERI Note: «close» (and back) return to the notes. */
@Composable
private fun NotesWikiScreen(wiki: NotesWiki, host: NotesHost?, tools: NoteTools?, onClose: () -> Unit) {
    val wikiHost = remember(wiki, host, tools) { wiki.asHost(host, tools) { NotesWikiLink.pageId = null; onClose() } }
    WikiSection(wikiHost, startPageId = NotesWikiLink.pageId)
}

/** The editor's place while no note is open (wide screens). */
@Composable
internal fun EmptyEditor(modifier: Modifier) {
    val c = BrainTheme.colors
    Box(modifier.background(c.bg), contentAlignment = Alignment.Center) {
        Column(horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(12.dp)) {
            EriOrb(size = 52.dp, mode = OrbMode.IDLE, style = OrbStyle.Status)
            Text(stringResource(Res.string.select_note), style = BrainType.body, color = c.t2)
        }
    }
}

private suspend fun newNote(env: NotesEnv, text: String, onChange: () -> Unit): String {
    val note = LocalNote(
        localId = env.newId(),
        title = io.github.enricof64.eri.notes.sync.NoteTitles.fromContent(text),
        content = text,
        modified = env.clock(),
        dirty = true,
        rev = 1,
    )
    env.store.insert(note)
    if (text.isNotBlank()) onChange()
    return note.localId
}

@Composable
private fun <T : ViewModel> rememberScreenViewModel(
    key: Any?, make: () -> T, kind: kotlin.reflect.KClass<T>, host: NotesHost? = null, name: String = "",
): T {
    // the host's own store (Android: the activity's) keeps it when the screen is recreated, e.g. a foldable unfolding
    val shared = host?.viewModelStoreOwner()
    if (shared != null) {
        return remember(shared, name) {
            ViewModelProvider.create(shared, viewModelFactory { addInitializer(kind) { make() } }).get("$name-${host?.scopeKey}", kind)
        }
    }
    val owner = remember(key) { ViewModelStore() }
    val vm = remember(owner) { ViewModelProvider.create(owner, viewModelFactory { addInitializer(kind) { make() } }).get(kind) }
    DisposableEffect(owner) { onDispose { owner.clear() } }
    return vm
}

/** Shown when the app has no profile (no server yet). */
/** The title and first-run line for the shared onboarding (the resources are internal to this module). */
@Composable
fun notesFirstRunTitle(): String = stringResource(Res.string.no_profile_title)

@Composable
fun notesFirstRunSubtitle(): String = stringResource(Res.string.no_profile_body)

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
private fun NotesListScreen(env: NotesEnv, onOpen: (String) -> Unit, onChange: () -> Unit, onScreen: (String) -> Unit) {
    val vm = rememberScreenViewModel(env, { NotesListViewModel(env.store, onChange, env.clock, env.newId) }, NotesListViewModel::class)
    val st by vm.state.collectAsState()
    val sync = env.sync?.status?.collectAsState()?.value
    var search by remember { mutableStateOf(env.devSearch.orEmpty()) }
    LaunchedEffect(search) { vm.search(search) }
    var creating by remember { mutableStateOf(false) }
    LaunchedEffect(creating) {
        if (creating) { onOpen(vm.newNote()); creating = false }
    }
    var newFolder by remember { mutableStateOf(false) }
    val drawer = rememberDrawerState(if (env.devDrawer) DrawerValue.Open else DrawerValue.Closed)
    HideKeyboardWhenDrawerOpens(drawer)
    val scope = rememberCoroutineScope()
    val wikiOn = rememberWikiOn(env.wiki)
    ModalNavigationDrawer(
        drawerState = drawer,
        scrimColor = Color.Black.copy(alpha = 0.45f),
        drawerContent = {
            NotesDrawerContent(st, sync, onPick = { pick ->
                when (pick) {
                    DrawerChoice.Wiki -> onScreen("wiki")
                    DrawerChoice.All -> vm.showFolder(null)
                    DrawerChoice.Favorites -> vm.showFavorites()
                    is DrawerChoice.Folder -> vm.showFolder(pick.path)
                    DrawerChoice.Trash -> onScreen("trash")
                    DrawerChoice.Settings -> onScreen("settings")
                }
                search = ""
                scope.launch { drawer.close() }
            }, onNewFolder = { newFolder = true; scope.launch { drawer.close() } }, trash = env.remote != null, settings = env.settings != null, wiki = wikiOn)
        },
    ) {
        NotesListContent(
            state = st, status = sync, now = env.clock(), dates = env.dates,
            onSearch = { search = it }, onOpen = onOpen, onNew = { creating = true },
            onMenu = { scope.launch { drawer.open() } },
            onSettings = if (env.settings != null) ({ onScreen("settings") }) else null,
        )
    }
    if (newFolder) {
        // a folder on Nextcloud Notes is a note's category: the new folder starts with a note in it
        NewFolderDialog(onDismiss = { newFolder = false }) { path -> scope.launch { vm.showFolder(path); onOpen(vm.newNote(category = path)) } }
    }
}

@Composable
internal fun NoteEditorScreen(
    env: NotesEnv, localId: String, onChange: () -> Unit, onClose: () -> Unit,
    modifier: Modifier = Modifier.fillMaxSize(), showBack: Boolean = true, listToggle: ListToggle? = null,
) {
    val host = env.host
    val vm = rememberScreenViewModel(localId, { EditorViewModel(env.store, localId, onChange, env.clock, env.scope) }, EditorViewModel::class, host, "editor-$localId")
    val st by vm.state.collectAsState()
    // Leaving the note saves it; so does leaving the app.
    DisposableEffect(vm) { onDispose { vm.close() } }
    LifecycleEventEffect(Lifecycle.Event.ON_STOP) { vm.flush() }
    LaunchedEffect(st.gone) { if (st.gone) onClose() }
    val text = rememberNoteTextState(localId, st.text) { vm.onText(it) }
    LaunchedEffect(st.externalRev) { if (st.note != null) text.external(st.text) }
    LaunchedEffect(env.devPreview) { if (env.devPreview) vm.togglePreview() }
    var folderDialog by remember { mutableStateOf(false) }
    var remindDialog by remember { mutableStateOf(false) }
    LaunchedEffect(env.devRemind, st.note != null) { if (env.devRemind && st.note != null) remindDialog = true }
    var folders by remember { mutableStateOf(emptyList<String>()) }
    LaunchedEffect(folderDialog) { if (folderDialog) folders = env.store.folders().map { it.path } }
    val note = st.note
    val readOnly = note?.readonly == true
    val untitled = stringResource(Res.string.untitled)
    val syncing = env.sync?.status?.collectAsState()?.value?.running == true
    // ── what the host decides: «ERI may read», the reachability rule, where a line to the person goes ──
    val eriOn = host?.eriReads() ?: env.settings?.eriReads ?: true
    val hostOnline = if (host != null) env.reachability?.onlineFlow?.collectAsState()?.value else null
    fun offline() = if (hostOnline != null) !hostOnline else env.sync?.status?.value?.offline == true
    var notice by remember { mutableStateOf<String?>(null) }
    LaunchedEffect(notice) { if (notice != null) { kotlinx.coroutines.delay(4500); notice = null } }
    /** [long]: the longer toast where the host shows toasts; otherwise the notice line under the note. */
    fun say(line: String, long: Boolean = true) { val toast = host?.toast; if (toast != null) toast(line, long) else notice = line }
    val preview = st.preview || readOnly
    // ── ERI: «Ask ERI» on the open note (the same NoteEri as Android) ──
    val summaryHeading = stringResource(Res.string.eri_summary_heading)
    val taskFrom = stringResource(Res.string.eri_task_from, "\u0000")
    val memoryText = stringResource(Res.string.eri_memory_text, "\u0000", "\u0001")
    val eri = remember(localId, env.eri) {
        env.eri?.let { backend ->
            NoteEri(
                scope = env.scope, backend = backend,
                note = { (vm.state.value.note?.title?.ifBlank { untitled } ?: untitled) to text.content },
                taskDescription = { t -> taskFrom.replace("\u0000", t) },
                memoryText = { t, b -> memoryText.replace("\u0000", t).replace("\u0001", b) },
            )
        }
    }
    val eriState by (eri?.state ?: remember { kotlinx.coroutines.flow.MutableStateFlow(EriState()) }).collectAsState()
    LaunchedEffect(eri, env.devEri, st.note != null) { if (env.devEri && st.note != null) eri?.open() }
    // «Ask ERI» may open the chat app with the note instead (Android)
    val askChat = host?.askChat()
    // ── images (stored next to the note on the server, SPEC §24.6) ──
    var uploading by remember { mutableStateOf(false) }
    val tools = env.tools
    val remoteApi = env.remote
    val addImage: (() -> Unit)? = if (tools != null && tools.canPickImage && remoteApi != null) {
        {
            if (offline()) {
                env.scope.launch { say(getString(Res.string.image_offline), long = false) }
            } else tools.pickImage { picked ->
                if (picked == null) return@pickImage
                uploading = true
                env.scope.launch {
                    try {
                        // the image lives next to the note on the server: a new note is sent first
                        val remote = ensureRemoteId(env.store, env.sync, localId, vm::flush)
                        if (remote == null) { say(getString(Res.string.image_needs_sync)); return@launch }
                        val img = remoteApi.addImage(remote, picked.bytes, picked.mime)
                        text.insertLines(listOf(img.markdown))
                    } catch (e: kotlinx.coroutines.CancellationException) {
                        throw e
                    } catch (e: Exception) {
                        say(getString(Res.string.image_failed, e.message ?: e::class.simpleName.orEmpty()))
                    } finally {
                        uploading = false
                    }
                }
            }
        }
    } else null
    // ── dictation: the host's live stream, or the server's speech-to-text after recording (online only) ──
    var recording by remember { mutableStateOf(false) }
    var transcribing by remember { mutableStateOf(false) }
    DisposableEffect(Unit) { onDispose { if (recording) tools?.stopRecording() } }
    val hostDictation = host?.dictation(!offline()) { said -> if (said.isNotBlank()) text.insertLines(listOf(said)) }
    val toggleDictation: (() -> Unit)? = if (hostDictation != null) hostDictation.toggle else if (tools != null && tools.canDictate && remoteApi != null) {
        {
            if (recording) {
                recording = false
                val wav = tools.stopRecording()
                if (wav != null) {
                    transcribing = true
                    env.scope.launch {
                        try {
                            val said = remoteApi.transcribe(wav, "audio/wav", tools.language).trim()
                            if (said.isBlank()) say(getString(Res.string.dictation_no_speech)) else text.insertLines(listOf(said))
                        } catch (e: kotlinx.coroutines.CancellationException) {
                            throw e
                        } catch (e: Exception) {
                            say(getString(Res.string.dictation_failed))
                        } finally {
                            transcribing = false
                        }
                    }
                }
            } else if (offline()) {
                env.scope.launch { say(getString(Res.string.dictation_offline), long = false) }
            } else tools.startRecording { ok ->
                if (ok) recording = true else env.scope.launch { say(getString(Res.string.mic_denied)) }
            }
        }
    } else null
    // ── drawings (SPEC §24.7): PNG + strokes next to the note; the host may keep drafts and the strokes of saved ones ──
    var drawing by remember(localId) { mutableStateOf<Pair<String?, io.github.enricof64.eri.notes.ink.InkDoc>?>(null) }
    var drawingSaving by remember { mutableStateOf(false) }
    val inkPng = tools?.ink
    val drafts = host?.inkDrafts
    val cacheScope = host?.cacheScope ?: env.hashCode().toString()
    fun openDrawing(path: String?) {
        if (path == null && drafts == null) { drawing = null to io.github.enricof64.eri.notes.ink.InkDoc(); return }
        env.scope.launch {
            val id = path?.let { io.github.enricof64.eri.notes.ink.InkPaths.id(it) }
            val draft = drafts?.draft(localId, id)
            if (path == null) { drawing = null to (draft ?: io.github.enricof64.eri.notes.ink.InkDoc()); return@launch }
            // an edited drawing: the draft of an unsaved edit, else its strokes (on the phone, else the server's)
            val doc = draft ?: id?.let { drafts?.saved(it) } ?: run {
                val remote = env.store.get(localId)?.remoteId
                if (remote == null || remoteApi == null || offline()) null
                else runCatching { io.github.enricof64.eri.notes.ink.InkDoc.parse(remoteApi.drawing(remote, NoteImagesCache.decodePath(path))) }.getOrNull()
            }
            if (doc == null) say(getString(Res.string.drawing_unavailable)) else drawing = path to doc
        }
    }
    fun saveDrawing(oldPath: String?, doc: io.github.enricof64.eri.notes.ink.InkDoc) {
        val oldId = oldPath?.let { io.github.enricof64.eri.notes.ink.InkPaths.id(it) }
        if (doc.strokes.isEmpty() && oldPath == null) { env.scope.launch { drafts?.dropDraft(localId, null) }; drawing = null; return }
        if (offline()) { env.scope.launch { say(getString(Res.string.drawing_offline)) }; return }
        drawingSaving = true
        env.scope.launch {
            try {
                // painting and encoding are CPU work: off the main thread
                val (sheet, png) = kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.Default) {
                    val sheet = io.github.enricof64.eri.notes.ink.renderInkSheet(doc)
                    sheet to inkPng?.png(doc, sheet)
                }
                if (png == null) return@launch
                val remote = ensureRemoteId(env.store, env.sync, localId, vm::flush)
                if (remote == null || remoteApi == null) { say(getString(Res.string.drawing_needs_sync)); return@launch }
                val json = doc.toJson()
                val saved = remoteApi.saveDrawing(remote, png, json)
                io.github.enricof64.eri.notes.ink.InkPaths.id(saved.path)?.let { drafts?.keep(it, json) }
                NoteImagesCache.put("$cacheScope:$remote:${saved.path}", sheet)
                val swapped = oldPath != null && text.replaceImage(oldPath, saved.markdown)
                if (!swapped) text.insertLines(listOf(saved.markdown))
                drafts?.dropDraft(localId, oldId)
                drawing = null
            } catch (e: kotlinx.coroutines.CancellationException) {
                throw e
            } catch (e: Exception) {
                say(getString(Res.string.drawing_failed, e.message ?: e::class.simpleName.orEmpty()))
            } finally {
                drawingSaving = false
            }
        }
    }
    val addDrawing: (() -> Unit)? = if (inkPng != null && remoteApi != null) ({ openDrawing(null) }) else null
    val decodeImage = host?.decodeImage
    val imageBlock: @Composable (NoteDoc.Image, (() -> Unit)?) -> Unit = { img, remove ->
        val remote = note?.remoteId
        val local = !img.path.contains("://") && remote != null && remoteApi != null
        NoteImageView(
            img,
            cacheKey = if (local) "$cacheScope:$remote:${img.path}" else null,
            load = if (local) ({ remoteApi!!.image(remote!!, NoteImagesCache.decodePath(img.path)) }) else null,
            onRemove = remove,
            // a drawing of this note opens in the drawing editor (edit mode only: remove != null)
            onOpen = if (local && remove != null && io.github.enricof64.eri.notes.ink.InkPaths.isDrawing(img.path)) ({ openDrawing(img.path) }) else null,
            editLabel = stringResource(Res.string.drawing_edit),
            decode = decodeImage ?: { it.decodeToImageBitmap() },
        )
    }
    drawing?.let { (path, doc) ->
        val oldId = path?.let { io.github.enricof64.eri.notes.ink.InkPaths.id(it) }
        DrawingScreen(
            initial = doc, saving = drawingSaving, onDone = { saveDrawing(path, it) },
            onDiscard = { env.scope.launch { drafts?.dropDraft(localId, oldId) }; drawing = null },
            modifier = if (host != null) modifier else Modifier,
            stylusKnown = remember { host?.stylusKnown ?: false },
            onStylusSeen = { host?.stylusSeen() },
            onChange = { d -> env.scope.launch { drafts?.saveDraft(localId, oldId, d) } },
            backHandler = { onBack -> host?.BackHandler(true, onBack) },
        )
        return
    }
    val noteTitle = note?.title?.ifBlank { untitled } ?: untitled
    val androidWording = host?.androidLists == true
    NoteEditorContent(
        note = note, text = text, save = st.save, syncing = syncing, preview = st.preview, chrome = EditorChrome(
            recording = hostDictation?.recording ?: recording, transcribing = hostDictation?.transcribing ?: transcribing, uploading = uploading,
            partial = hostDictation?.partial.orEmpty(), eriEnabled = eriOn, notice = notice,
        ),
        eri = eriState,
        eriActions = noteEriActions(eri, eriState, text, summaryHeading),
        assistantName = host?.assistantName ?: io.github.enricof64.eri.ui.theme.LocalAssistantName.current.ifBlank { ERI_NAME }, nowSeconds = env.clock(), dates = env.dates,
        onBack = { vm.flush(); onClose() },
        onStar = vm::toggleFavorite,
        onTogglePreview = vm::togglePreview,
        onMoveFolder = { folderDialog = true },
        onDelete = { vm.delete(); onClose() },
        onResolveConflict = vm::resolveConflict,
        image = imageBlock,
        modifier = modifier,
        showBack = showBack,
        listToggle = listToggle,
        onShare = env.share?.let { share -> { share(noteTitle, text.content) } },
        onAskEri = askChat?.let { open -> { open(noteTitle, text.content) } }
            ?: eri?.let { e -> { if (eriOn) e.open() else e.show() } },
        onAskChat = askChat?.let { open -> { open(noteTitle, text.content) } },
        onRemind = if (host?.reminderDialog != null) (if (host.canRemind(note)) ({ remindDialog = true }) else null)
            else if (note != null && !readOnly && env.reminders?.available == true) ({ remindDialog = true }) else null,
        onImage = addImage, onDraw = addDrawing, onMic = toggleDictation,
        onOrb = eri?.let { e -> { if (eriOn) e.open() else e.show() } },
        // «0 minutes ago» where iOS says «now»: the card's wording on Android
        justNow = if (androidWording) "" else stringResource(Res.string.age_now), justNowSeconds = if (androidWording) 0 else 60,
        backHandler = { enabled, onBack -> host?.BackHandler(enabled, onBack) },
        keepScreenOn = { awake -> host?.KeepScreenOn(awake) },
    )
    val remind = env.reminders
    val hostRemind = host?.reminderDialog
    val remoteId = note?.remoteId
    if (remindDialog && hostRemind != null && note != null && remoteId != null) {
        hostRemind(remoteId, noteTitle, !offline()) { remindDialog = false }
    } else if (remindDialog && hostRemind == null && remind != null && note != null) {
        NoteReminderDialog(
            remind, localId = localId, remoteId = note.remoteId, title = note.title.ifBlank { untitled },
            online = env.sync?.status?.value?.offline != true, now = env.clock, dates = env.dates,
            onDismiss = { remindDialog = false },
        )
    }
    if (folderDialog) MoveFolderDialog(note?.category, folders, onDismiss = { folderDialog = false }, onSave = vm::setCategory)
}

/** What the assistant is called in the editor (Android reads it from the profile's brand; the iOS app is ERI Note). */
private const val ERI_NAME = "ERI"

/** The note a reminder's tap means: `r:<remote id>` or `l:<local id>` (a bare local id works too). */
internal fun noteForKey(notes: List<LocalNote>, key: String): LocalNote? = when {
    key.startsWith("r:") -> key.removePrefix("r:").toLongOrNull()?.let { id -> notes.firstOrNull { it.remoteId == id } }
    key.startsWith("l:") -> notes.firstOrNull { it.localId == key.removePrefix("l:") }
    else -> notes.firstOrNull { it.localId == key }
}
