package io.github.enricof64.eri.notes.ui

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
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.automirrored.rounded.FormatListBulleted
import androidx.compose.material.icons.rounded.Add
import androidx.compose.material.icons.rounded.CheckBox
import androidx.compose.material.icons.rounded.Code
import androidx.compose.material.icons.rounded.Delete
import androidx.compose.material.icons.rounded.FormatBold
import androidx.compose.material.icons.rounded.FormatClear
import androidx.compose.material.icons.rounded.Looks3
import androidx.compose.material.icons.rounded.LooksOne
import androidx.compose.material.icons.rounded.LooksTwo
import androidx.compose.material.icons.rounded.Star
import androidx.compose.material.icons.rounded.StarBorder
import androidx.compose.material.icons.rounded.Title
import androidx.compose.material3.AlertDialog
import androidx.compose.foundation.layout.widthIn
import androidx.compose.material.icons.outlined.Folder
import androidx.compose.material.icons.rounded.DoneAll
import androidx.compose.material.icons.rounded.DriveFileMove
import androidx.compose.material.icons.rounded.Edit
import androidx.compose.material.icons.rounded.MoreVert
import androidx.compose.material.icons.rounded.Share
import androidx.compose.material.icons.rounded.Visibility
import androidx.compose.ui.text.style.TextDecoration
import io.github.enricof64.eri.ui.components.MarkdownText
import androidx.compose.material3.DrawerValue
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.ModalNavigationDrawer
import androidx.compose.material3.rememberDrawerState
import androidx.compose.runtime.rememberCoroutineScope
import kotlinx.coroutines.launch
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.LocalContentColor
import androidx.compose.material3.IconButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.shadow
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.ViewModelProvider
import androidx.lifecycle.ViewModelStore
import androidx.lifecycle.compose.LifecycleEventEffect
import androidx.lifecycle.viewmodel.viewModelFactory
import io.github.enricof64.eri.notes.data.LocalNote
import io.github.enricof64.eri.notes.data.NoteQuery
import io.github.enricof64.eri.notes.data.NoteStore
import io.github.enricof64.eri.notes.resources.Res
import io.github.enricof64.eri.notes.resources.*
import io.github.enricof64.eri.notes.sync.NotesRemote
import io.github.enricof64.eri.notes.sync.SyncCoordinator
import org.jetbrains.compose.resources.getString
import io.github.enricof64.eri.notes.eri.EriState
import io.github.enricof64.eri.notes.eri.NoteEri
import io.github.enricof64.eri.ui.components.EriOrb
import io.github.enricof64.eri.ui.components.OrbMode
import io.github.enricof64.eri.ui.components.OrbStyle
import androidx.compose.material.icons.rounded.Psychology
import androidx.compose.material.icons.rounded.NotificationsActive
import androidx.compose.material.icons.rounded.Image
import androidx.compose.material.icons.rounded.Draw
import androidx.compose.material.icons.rounded.Mic
import androidx.compose.material.icons.rounded.Stop
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.components.BrainSearchField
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
    /** SPEC §470: the texts the share extension left for this app (already the note's content); each call hands them over once. Null = no extension. */
    val shareDrain: (suspend () -> List<String>)? = null,
)

/** ERI Note's screens on any platform: the list (search, folders, favorites) and the editor with its format pill. */
@Composable
fun NotesApp(env: NotesEnv) {
    var openId by remember { mutableStateOf<String?>(null) }
    var screen by remember { mutableStateOf(env.devScreen) }
    val onChange = remember(env) { { env.sync?.requestSoon(); Unit } }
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
    suspend fun takeShares() { env.shareDrain?.invoke()?.forEach { openId = newNote(env, it, onChange) } }
    LaunchedEffect(env) { takeShares() }
    LifecycleEventEffect(Lifecycle.Event.ON_RESUME) { env.scope.launch { takeShares() } }
    CompositionLocalProvider(LocalNoteScale provides (env.settings?.textSize?.scale ?: 1f)) {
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
            else -> NotesListScreen(env, onOpen = { openId = it }, onChange = onChange, onScreen = { screen = it })
        }
        notice?.let { ConflictNoticeBar(it, Modifier.align(Alignment.BottomCenter)) { notice = null } }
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
private fun <T : androidx.lifecycle.ViewModel> rememberScreenViewModel(key: Any?, make: () -> T, kind: kotlin.reflect.KClass<T>): T {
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
    val scope = rememberCoroutineScope()
    ModalNavigationDrawer(
        drawerState = drawer,
        scrimColor = Color.Black.copy(alpha = 0.45f),
        drawerContent = {
            NotesDrawerContent(st, sync, onPick = { pick ->
                when (pick) {
                    DrawerChoice.All -> vm.showFolder(null)
                    DrawerChoice.Favorites -> vm.showFavorites()
                    is DrawerChoice.Folder -> vm.showFolder(pick.path)
                    DrawerChoice.Trash -> onScreen("trash")
                    DrawerChoice.Settings -> onScreen("settings")
                }
                search = ""
                scope.launch { drawer.close() }
            }, onNewFolder = { newFolder = true; scope.launch { drawer.close() } }, trash = env.remote != null, settings = env.settings != null)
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
        NoteFolderDialog(
            title = stringResource(Res.string.new_folder), initial = "", folders = emptyList(),
            confirm = stringResource(Res.string.new_folder_create),
            onDismiss = { newFolder = false },
            onSave = { name ->
                newFolder = false
                val path = cleanFolderPath(name)
                // a folder on Nextcloud Notes is a note's category: the new folder starts with a note in it
                if (path.isNotEmpty()) scope.launch { vm.showFolder(path); onOpen(vm.newNote(category = path)) }
            },
        )
    }
}

@Composable
private fun NoteEditorScreen(env: NotesEnv, localId: String, onChange: () -> Unit, onClose: () -> Unit) {
    val c = BrainTheme.colors
    val vm = rememberScreenViewModel(localId, { EditorViewModel(env.store, localId, onChange, env.clock, env.scope) }, EditorViewModel::class)
    val st by vm.state.collectAsState()
    // Leaving the note saves it; so does leaving the app.
    DisposableEffect(vm) { onDispose { vm.close() } }
    LifecycleEventEffect(Lifecycle.Event.ON_STOP) { vm.flush() }
    LaunchedEffect(st.gone) { if (st.gone) onClose() }
    val text = rememberNoteTextState(localId, st.text) { vm.onText(it) }
    LaunchedEffect(st.externalRev) { if (st.note != null) text.external(st.text) }
    LaunchedEffect(env.devPreview) { if (env.devPreview) vm.togglePreview() }
    var confirmDelete by remember { mutableStateOf(false) }
    var folderDialog by remember { mutableStateOf(false) }
    var remindDialog by remember { mutableStateOf(false) }
    LaunchedEffect(env.devRemind, st.note != null) { if (env.devRemind && st.note != null) remindDialog = true }
    var menu by remember { mutableStateOf(false) }
    var folders by remember { mutableStateOf(emptyList<String>()) }
    LaunchedEffect(folderDialog) { if (folderDialog) folders = env.store.folders().map { it.path } }
    val note = st.note
    val readOnly = note?.readonly == true
    val untitled = stringResource(Res.string.untitled)
    val syncing = env.sync?.status?.collectAsState()?.value?.running == true
    val preview = st.preview || readOnly
    // ── ERI: «Ask ERI» on the open note (the same NoteEri as Android) ──
    val eriOn = env.settings?.eriReads ?: true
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
    // ── images (stored next to the note on the server, SPEC §24.6) ──
    var uploading by remember { mutableStateOf(false) }
    var notice by remember { mutableStateOf<String?>(null) }
    LaunchedEffect(notice) { if (notice != null) { kotlinx.coroutines.delay(4500); notice = null } }
    val tools = env.tools
    val remoteApi = env.remote
    val addImage: (() -> Unit)? = if (tools != null && tools.canPickImage && remoteApi != null) {
        {
            if (env.sync?.status?.value?.offline == true) {
                env.scope.launch { notice = getString(Res.string.image_offline) }
            } else tools.pickImage { picked ->
                if (picked == null) return@pickImage
                uploading = true
                env.scope.launch {
                    try {
                        // the image lives next to the note on the server: a new note is sent first
                        var remote = env.store.get(localId)?.remoteId
                        if (remote == null) {
                            vm.flush()
                            env.sync?.syncNow(force = true)
                            remote = env.store.get(localId)?.remoteId
                        }
                        if (remote == null) { notice = getString(Res.string.image_needs_sync); return@launch }
                        val img = remoteApi.addImage(remote, picked.bytes, picked.mime)
                        text.insertLines(listOf(img.markdown))
                    } catch (e: kotlinx.coroutines.CancellationException) {
                        throw e
                    } catch (e: Exception) {
                        notice = getString(Res.string.image_failed, e.message ?: e::class.simpleName.orEmpty())
                    } finally {
                        uploading = false
                    }
                }
            }
        }
    } else null
    // ── dictation (the server's speech-to-text, online only) ──
    var recording by remember { mutableStateOf(false) }
    var transcribing by remember { mutableStateOf(false) }
    DisposableEffect(Unit) { onDispose { if (recording) tools?.stopRecording() } }
    val toggleDictation: (() -> Unit)? = if (tools != null && tools.canDictate && remoteApi != null) {
        {
            if (recording) {
                recording = false
                val wav = tools.stopRecording()
                if (wav != null) {
                    transcribing = true
                    env.scope.launch {
                        try {
                            val said = remoteApi.transcribe(wav, "audio/wav", tools.language).trim()
                            if (said.isBlank()) notice = getString(Res.string.dictation_no_speech) else text.insertLines(listOf(said))
                        } catch (e: kotlinx.coroutines.CancellationException) {
                            throw e
                        } catch (e: Exception) {
                            notice = getString(Res.string.dictation_failed)
                        } finally {
                            transcribing = false
                        }
                    }
                }
            } else if (env.sync?.status?.value?.offline == true) {
                env.scope.launch { notice = getString(Res.string.dictation_offline) }
            } else tools.startRecording { ok ->
                if (ok) recording = true else env.scope.launch { notice = getString(Res.string.mic_denied) }
            }
        }
    } else null
    // ── drawings (SPEC §24.7): PNG + strokes next to the note ──
    var drawing by remember(localId) { mutableStateOf<Pair<String?, io.github.enricof64.eri.notes.ink.InkDoc>?>(null) }
    var drawingSaving by remember { mutableStateOf(false) }
    val inkPng = tools?.ink
    fun openDrawing(path: String?) {
        if (path == null) { drawing = null to io.github.enricof64.eri.notes.ink.InkDoc(); return }
        env.scope.launch {
            val remote = env.store.get(localId)?.remoteId
            val doc = if (remote == null || remoteApi == null || env.sync?.status?.value?.offline == true) null
            else runCatching { io.github.enricof64.eri.notes.ink.InkDoc.parse(remoteApi.drawing(remote, NoteImagesCache.decodePath(path))) }.getOrNull()
            if (doc == null) notice = getString(Res.string.drawing_unavailable) else drawing = path to doc
        }
    }
    fun saveDrawing(oldPath: String?, doc: io.github.enricof64.eri.notes.ink.InkDoc) {
        if (doc.strokes.isEmpty() && oldPath == null) { drawing = null; return }
        if (env.sync?.status?.value?.offline == true) { env.scope.launch { notice = getString(Res.string.drawing_offline) }; return }
        drawingSaving = true
        env.scope.launch {
            try {
                val sheet = io.github.enricof64.eri.notes.ink.renderInkSheet(doc)
                val png = inkPng?.encodePng(sheet) ?: return@launch
                var remote = env.store.get(localId)?.remoteId
                if (remote == null) {
                    vm.flush()
                    env.sync?.syncNow(force = true)
                    remote = env.store.get(localId)?.remoteId
                }
                if (remote == null || remoteApi == null) { notice = getString(Res.string.drawing_needs_sync); return@launch }
                val saved = remoteApi.saveDrawing(remote, png, doc.toJson())
                NoteImagesCache.put("${env.hashCode()}:$remote:${saved.path}", sheet)
                val swapped = oldPath != null && text.replaceImage(oldPath, saved.markdown)
                if (!swapped) text.insertLines(listOf(saved.markdown))
                drawing = null
            } catch (e: kotlinx.coroutines.CancellationException) {
                throw e
            } catch (e: Exception) {
                notice = getString(Res.string.drawing_failed, e.message ?: e::class.simpleName.orEmpty())
            } finally {
                drawingSaving = false
            }
        }
    }
    val addDrawing: (() -> Unit)? = if (inkPng != null && remoteApi != null) ({ openDrawing(null) }) else null
    var speaking by remember { mutableStateOf(false) }
    LaunchedEffect(eriState.answers) {
        if (eriState.answers > 0) { speaking = true; kotlinx.coroutines.delay(2400); speaking = false }
    }
    val orbMode = when {
        eriState.busy -> OrbMode.THINKING
        eriState.failure != null -> OrbMode.ERROR
        speaking -> OrbMode.SPEAKING
        else -> OrbMode.IDLE
    }
    val imageBlock: @Composable (NoteDoc.Image, (() -> Unit)?) -> Unit = { img, remove ->
        val remote = note?.remoteId
        val local = !img.path.contains("://") && remote != null && remoteApi != null
        NoteImageView(
            img,
            cacheKey = if (local) "${env.hashCode()}:$remote:${img.path}" else null,
            load = if (local) ({ remoteApi!!.image(remote!!, NoteImagesCache.decodePath(img.path)) }) else null,
            onRemove = remove,
            // a drawing of this note opens in the drawing editor (edit mode only: remove != null)
            onOpen = if (local && remove != null && io.github.enricof64.eri.notes.ink.InkPaths.isDrawing(img.path)) ({ openDrawing(img.path) }) else null,
            editLabel = stringResource(Res.string.drawing_edit),
        )
    }
    drawing?.let { (path, doc) ->
        DrawingScreen(initial = doc, saving = drawingSaving, onDone = { saveDrawing(path, it) }, onDiscard = { drawing = null })
        return
    }
    Box(Modifier.fillMaxSize().statusBarsPadding()) {
        Column(Modifier.fillMaxSize()) {
            Row(Modifier.fillMaxWidth().height(56.dp).padding(horizontal = 8.dp), verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(2.dp)) {
                TopIcon(Icons.AutoMirrored.Rounded.ArrowBack, stringResource(Res.string.back)) { vm.flush(); onClose() }
                Spacer(Modifier.weight(1f))
                if (note != null && !readOnly) {
                    TopIcon(if (note.favorite) Icons.Rounded.Star else Icons.Rounded.StarBorder,
                        stringResource(if (note.favorite) Res.string.favorite_remove else Res.string.favorite_add),
                        tint = if (note.favorite) c.amber else c.t1) { vm.toggleFavorite() }
                }
                if (env.share != null) TopIcon(Icons.Rounded.Share, stringResource(Res.string.share)) {
                    env.share.invoke(note?.title?.ifBlank { untitled } ?: untitled, text.content)
                }
                Box {
                    TopIcon(Icons.Rounded.MoreVert, stringResource(Res.string.more)) { menu = true }
                    DropdownMenu(expanded = menu, onDismissRequest = { menu = false }, containerColor = c.s1) {
                        DropdownMenuItem(text = { Text(stringResource(if (st.preview) Res.string.edit else Res.string.preview)) },
                            leadingIcon = { Icon(if (st.preview) Icons.Rounded.Edit else Icons.Rounded.Visibility, null) },
                            onClick = { menu = false; vm.togglePreview() })
                        if (eri != null) {
                            DropdownMenuItem(text = { Text(stringResource(Res.string.ask_eri, ERI_NAME)) },
                                leadingIcon = { Icon(Icons.Rounded.Psychology, null) },
                                onClick = { menu = false; if (eriOn) eri.open() else eri.show() })
                        }
                        if (note != null && !readOnly && env.reminders?.available == true) {
                            DropdownMenuItem(text = { Text(stringResource(Res.string.remind_me)) },
                                leadingIcon = { Icon(Icons.Rounded.NotificationsActive, null) },
                                onClick = { menu = false; remindDialog = true })
                        }
                        if (note != null && !readOnly) {
                            DropdownMenuItem(text = { Text(stringResource(Res.string.move_folder)) },
                                leadingIcon = { Icon(Icons.Rounded.DriveFileMove, null) },
                                onClick = { menu = false; folderDialog = true })
                            DropdownMenuItem(text = { Text(stringResource(Res.string.delete_note)) },
                                leadingIcon = { Icon(Icons.Rounded.Delete, null) },
                                onClick = { menu = false; confirmDelete = true })
                        }
                    }
                }
            }
            Column(
                Modifier.weight(1f).fillMaxWidth().verticalScroll(rememberScrollState())
                    .padding(start = 22.dp, end = 22.dp, top = 4.dp, bottom = 140.dp),
                verticalArrangement = Arrangement.spacedBy(14.dp),
            ) {
                if (note?.conflict == true) ConflictBanner(onResolve = vm::resolveConflict)
                if (note != null) {
                    MetaRow(note, saveLabel(note, st.save, syncing), env.clock(), env.dates, readOnly) { folderDialog = true }
                }
                if (preview) {
                    NoteTitleField(text, readOnly = true, placeholder = stringResource(Res.string.title_hint))
                    NotePreview(text.parts.body, enabled = !readOnly, onToggle = { i -> text.toggleCheck(i) }, image = imageBlock)
                } else {
                    NoteTitleField(text, readOnly = false, placeholder = stringResource(Res.string.title_hint))
                    NoteBodyBlocks(text, readOnly = false, placeholder = stringResource(Res.string.editor_hint), image = imageBlock)
                }
            }
        }
        if (!preview) {
            Column(Modifier.align(Alignment.BottomCenter).fillMaxWidth().imePadding().navigationBarsPadding()) {
                if (eri != null && eriState.open) {
                    NoteEriPopup(eriState, orbMode, ERI_NAME, eriOn,
                        NoteEriActions(
                            summarize = eri::summarize, tasks = eri::proposeTasks, remember = eri::remember,
                            toggleTask = eri::toggleTask, createTasks = eri::createTasks,
                            addSummary = {
                                eriState.summary?.let { sm ->
                                    text.insertLines(listOf("", summaryHeading) + sm.lines())
                                    eri.summaryAdded()
                                }
                            },
                            retry = eri::retry, close = eri::close,
                        ),
                        onAskChat = null,
                        modifier = Modifier.padding(start = 14.dp, end = 14.dp, bottom = 10.dp))
                }
                val hint = when {
                    recording -> stringResource(Res.string.dictating)
                    transcribing -> stringResource(Res.string.transcribing)
                    uploading -> stringResource(Res.string.image_uploading)
                    else -> notice
                }
                if (hint != null) {
                    Row(Modifier.padding(start = 26.dp, end = 26.dp, bottom = 6.dp), verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        if (!recording && (uploading || transcribing)) androidx.compose.material3.CircularProgressIndicator(Modifier.size(12.dp), color = c.t3, strokeWidth = 1.5.dp)
                        Text(hint, style = BrainType.mono.copy(fontSize = 11.5.sp), color = c.t3, maxLines = 2, overflow = TextOverflow.Ellipsis)
                    }
                }
                FormatPill(
                    state = text,
                    onImage = addImage, onDraw = addDrawing, onMic = toggleDictation, recording = recording, busy = uploading || transcribing,
                    onOrb = eri?.let { e -> { if (eriOn) e.open() else e.show() } },
                    orbMode = orbMode,
                    modifier = Modifier.padding(start = 12.dp, end = 12.dp, bottom = 12.dp),
                )
            }
        }
    }
    if (confirmDelete) {
        AlertDialog(
            onDismissRequest = { confirmDelete = false },
            containerColor = c.s1,
            title = { Text(stringResource(Res.string.delete_note)) },
            text = { Text(stringResource(Res.string.delete_note_text, note?.title?.ifBlank { untitled } ?: untitled)) },
            confirmButton = { TextButton(onClick = { confirmDelete = false; vm.delete(); onClose() }) { Text(stringResource(Res.string.delete), color = c.rose) } },
            dismissButton = { TextButton(onClick = { confirmDelete = false }) { Text(stringResource(Res.string.cancel), color = c.t2) } },
        )
    }
    val remind = env.reminders
    if (remindDialog && remind != null && note != null) {
        NoteReminderDialog(
            remind, localId = localId, remoteId = note.remoteId, title = note.title.ifBlank { untitled },
            online = env.sync?.status?.value?.offline != true, now = env.clock, dates = env.dates,
            onDismiss = { remindDialog = false },
        )
    }
    if (folderDialog) {
        NoteFolderDialog(
            title = stringResource(Res.string.move_folder), initial = note?.category.orEmpty(), folders = folders,
            confirm = stringResource(Res.string.save),
            onDismiss = { folderDialog = false },
            onSave = { folderDialog = false; vm.setCategory(it) },
        )
    }
}

@Composable
private fun TopIcon(icon: ImageVector, label: String, tint: Color = BrainTheme.colors.t1, onClick: () -> Unit) {
    IconButton(onClick = onClick, modifier = Modifier.size(44.dp)) { Icon(icon, label, tint = tint, modifier = Modifier.size(22.dp)) }
}

/** Folder chip (outline, tap = move) + date (Mono) + the autosave state. */
@Composable
private fun MetaRow(n: LocalNote, save: String, now: Long, dates: NoteDates, readOnly: Boolean, onFolder: () -> Unit) {
    val c = BrainTheme.colors
    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        Row(
            Modifier.height(26.dp).clip(CircleShape).border(1.dp, c.line2, CircleShape)
                .clickable(enabled = !readOnly, role = Role.Button, onClick = onFolder).padding(horizontal = 10.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(4.dp),
        ) {
            Icon(Icons.Outlined.Folder, null, tint = c.t2, modifier = Modifier.size(15.dp))
            Text(n.category.ifEmpty { stringResource(Res.string.no_folder) }, style = BrainType.label.copy(fontSize = 12.sp), color = c.t2,
                maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.widthIn(max = 160.dp))
        }
        Text(NotePeriods.cardDate(n.modified, now, dates, stringResource(Res.string.age_now)), style = BrainType.mono.copy(fontSize = 11.5.sp), color = c.t3, maxLines = 1)
        Spacer(Modifier.weight(1f))
        Text(save, style = BrainType.mono.copy(fontSize = 11.sp), color = c.t3, maxLines = 1)
    }
}

@Composable
private fun ConflictBanner(onResolve: () -> Unit) {
    val c = BrainTheme.colors
    val shape = RoundedCornerShape(16.dp)
    Column(Modifier.fillMaxWidth().clip(shape).background(c.roseContainer).padding(14.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Text(stringResource(Res.string.conflict_banner), style = BrainType.bodySmall, color = c.t1)
        Row(Modifier.align(Alignment.End).clip(CircleShape).clickable(onClick = onResolve).padding(horizontal = 10.dp, vertical = 6.dp),
            verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            Icon(Icons.Rounded.DoneAll, null, tint = c.t1, modifier = Modifier.size(18.dp))
            Text(stringResource(Res.string.conflict_resolve), style = BrainType.label, color = c.t1)
        }
    }
}

/** Rendered Markdown (preview / read-only): checklist items are real boxes. */
@Composable
private fun NotePreview(body: String, enabled: Boolean, onToggle: (Int) -> Unit, image: @Composable (NoteDoc.Image, (() -> Unit)?) -> Unit) {
    val c = BrainTheme.colors
    val scale = LocalNoteScale.current
    val blocks = remember(body) { NoteDoc.blocks(body) }
    // MarkdownText sets no colour of its own and there is no Surface here: without this the paragraphs are black on the dark background
    CompositionLocalProvider(LocalContentColor provides c.t1) {
    Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
        blocks.forEachIndexed { i, b ->
            when (b) {
                is NoteDoc.Text -> if (b.text.isNotBlank()) MarkdownText(b.text)
                is NoteDoc.Check -> Row(Modifier.fillMaxWidth().padding(start = (b.depth * 22).dp, top = 4.dp, bottom = 4.dp),
                    verticalAlignment = Alignment.Top, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                    CheckBox20(b.checked, enabled = enabled, onToggle = { onToggle(i) })
                    Text(b.text, style = BrainType.body.copy(fontSize = 15.5.sp * scale, lineHeight = 21.7.sp * scale),
                        textDecoration = if (b.checked) TextDecoration.LineThrough else null,
                        color = if (b.checked) c.t3 else c.t1)
                }
                is NoteDoc.Image -> image(b, null)
            }
        }
    }
    }
}

@Composable
private fun saveLabel(n: LocalNote?, save: SaveState, syncing: Boolean): String = when {
    n == null -> ""
    n.readonly -> stringResource(Res.string.read_only)
    save == SaveState.EDITING -> stringResource(Res.string.save_editing)
    save == SaveState.PENDING && syncing -> stringResource(Res.string.syncing)
    save == SaveState.PENDING -> stringResource(Res.string.save_pending)
    else -> stringResource(Res.string.save_synced)
}

/**
 * The format pill (the same pill as Android's editor): bold, headings and code (one menu), bullet list, checklist item,
 * then the tools the platform can do ([onImage], [onDraw], [onMic]) and the ERI orb at the end ([onOrb]).
 * Acts where the cursor is.
 */
@Composable
fun FormatPill(
    state: NoteTextState,
    modifier: Modifier = Modifier,
    onImage: (() -> Unit)? = null,
    onDraw: (() -> Unit)? = null,
    onMic: (() -> Unit)? = null,
    recording: Boolean = false,
    busy: Boolean = false,
    onOrb: (() -> Unit)? = null,
    orbMode: OrbMode = OrbMode.IDLE,
) {
    val c = BrainTheme.colors
    var menu by remember { mutableStateOf(false) }
    Row(
        modifier.fillMaxWidth().height(56.dp)
            .shadow(16.dp, CircleShape, ambientColor = Color.Black.copy(alpha = 0.25f), spotColor = Color.Black.copy(alpha = 0.4f))
            .clip(CircleShape).background(c.s1).border(1.dp, c.line2, CircleShape).padding(start = 8.dp, end = 6.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(2.dp),
    ) {
        PillTool(Icons.Rounded.FormatBold, stringResource(Res.string.fmt_bold), onClick = state::bold)
        Box {
            PillTool(Icons.Rounded.Title, stringResource(Res.string.fmt_heading), onClick = { menu = true })
            DropdownMenu(expanded = menu, onDismissRequest = { menu = false }, containerColor = c.s1) {
                MenuItem(Res.string.fmt_heading_1, Icons.Rounded.LooksOne) { menu = false; state.heading(1) }
                MenuItem(Res.string.fmt_heading_2, Icons.Rounded.LooksTwo) { menu = false; state.heading(2) }
                MenuItem(Res.string.fmt_heading_3, Icons.Rounded.Looks3) { menu = false; state.heading(3) }
                MenuItem(Res.string.fmt_heading_normal, Icons.Rounded.FormatClear) { menu = false; state.heading(0) }
                HorizontalDivider(color = c.line2)
                MenuItem(Res.string.fmt_code_inline, Icons.Rounded.Code) { menu = false; state.code() }
                MenuItem(Res.string.fmt_code_block, Icons.Rounded.Code) { menu = false; state.codeBlock() }
            }
        }
        PillTool(Icons.AutoMirrored.Rounded.FormatListBulleted, stringResource(Res.string.fmt_bullet), onClick = state::bullet)
        PillTool(Icons.Rounded.CheckBox, stringResource(Res.string.fmt_checklist), onClick = state::checklist)
        if (onImage != null) PillTool(Icons.Rounded.Image, stringResource(Res.string.fmt_image), enabled = !busy, onClick = onImage)
        if (onDraw != null) PillTool(Icons.Rounded.Draw, stringResource(Res.string.drawing_new), onClick = onDraw)
        if (onMic != null) {
            if (recording) {
                Box(Modifier.size(40.dp).clip(CircleShape).background(c.t1).clickable(role = Role.Button, onClick = onMic),
                    contentAlignment = Alignment.Center) {
                    Icon(Icons.Rounded.Stop, stringResource(Res.string.dictate_stop), tint = c.bg, modifier = Modifier.size(21.dp))
                }
            } else PillTool(Icons.Rounded.Mic, stringResource(Res.string.dictate), enabled = !busy, onClick = onMic)
        }
        if (onOrb != null) {
            Spacer(Modifier.weight(1f))
            Box(Modifier.size(44.dp).clip(CircleShape).clickable(role = Role.Button, onClickLabel = stringResource(Res.string.eri_ask), onClick = onOrb),
                contentAlignment = Alignment.Center) {
                EriOrb(size = 44.dp, mode = orbMode, style = OrbStyle(core = 0.62f))
            }
        }
    }
}

/** What the assistant is called in the editor (Android reads it from the profile's brand; the iOS app is ERI Note). */
private const val ERI_NAME = "ERI"

@Composable
private fun MenuItem(label: org.jetbrains.compose.resources.StringResource, icon: ImageVector, onClick: () -> Unit) {
    DropdownMenuItem(text = { Text(stringResource(label)) }, leadingIcon = { Icon(icon, null) }, onClick = onClick)
}

@Composable
private fun PillTool(icon: ImageVector, label: String, enabled: Boolean = true, onClick: () -> Unit) {
    val c = BrainTheme.colors
    Box(
        Modifier.size(40.dp).clip(CircleShape).clickable(enabled = enabled, role = Role.Button, onClick = onClick).semantics { contentDescription = label },
        contentAlignment = Alignment.Center,
    ) { Icon(icon, null, tint = if (enabled) c.t1 else c.t3, modifier = Modifier.size(21.dp)) }
}

/** The note a reminder's tap means: `r:<remote id>` or `l:<local id>` (a bare local id works too). */
internal fun noteForKey(notes: List<LocalNote>, key: String): LocalNote? = when {
    key.startsWith("r:") -> key.removePrefix("r:").toLongOrNull()?.let { id -> notes.firstOrNull { it.remoteId == id } }
    key.startsWith("l:") -> notes.firstOrNull { it.localId == key.removePrefix("l:") }
    else -> notes.firstOrNull { it.localId == key }
}
