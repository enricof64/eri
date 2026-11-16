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
import io.github.enricof64.eri.notes.eri.EriState
import io.github.enricof64.eri.notes.eri.NoteEri
import io.github.enricof64.eri.ui.components.EriOrb
import io.github.enricof64.eri.ui.components.OrbMode
import io.github.enricof64.eri.ui.components.OrbStyle
import androidx.compose.material.icons.rounded.Psychology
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
)

/** ERI Note's screens on any platform: the list (search, folders, favorites) and the editor with its format pill. */
@Composable
fun NotesApp(env: NotesEnv) {
    var openId by remember { mutableStateOf<String?>(null) }
    var screen by remember { mutableStateOf(env.devScreen) }
    val onChange = remember(env) { { env.sync?.requestSoon(); Unit } }
    LaunchedEffect(env) {
        val sync = env.sync ?: return@LaunchedEffect
        sync.refresh()
        sync.syncNow()
    }
    LaunchedEffect(env.devOpen) {
        val want = env.devOpen ?: return@LaunchedEffect
        // the first sync fills the store: look until the note is there
        repeat(40) {
            val n = env.store.list(NoteQuery()).firstOrNull { it.title == want || it.localId == want }
            if (n != null) { openId = n.localId; return@LaunchedEffect }
            kotlinx.coroutines.delay(250)
        }
    }
    LaunchedEffect(env.devNewText) {
        val text = env.devNewText ?: return@LaunchedEffect
        openId = newNote(env, text, onChange)
    }
    CompositionLocalProvider(LocalNoteScale provides (env.settings?.textSize?.scale ?: 1f)) {
    Box(Modifier.fillMaxSize().background(BrainTheme.colors.bg)) {
        val id = openId
        val settings = env.settings
        val remote = env.remote
        when {
            id != null -> NoteEditorScreen(env, id, onChange = onChange, onClose = { openId = null })
            screen == "settings" && settings != null -> NoteSettingsScreen(env.sync?.status?.collectAsState()?.value, env.clock(), env.dates, settings,
                onSyncNow = { env.scope.launch { env.sync?.syncNow(force = true) } }, onBack = { screen = null }, initiallyOpen = if (env.devScreen == "settings") "theme" else null, showEri = env.eri != null)
            screen == "trash" && remote != null -> {
                val vm = rememberScreenViewModel(remote, { NotesTrashViewModel(remote, { env.sync?.syncNow(force = true); Unit }) }, NotesTrashViewModel::class)
                TrashScreen(vm, env.clock(), onBack = { screen = null })
            }
            else -> NotesListScreen(env, onOpen = { openId = it }, onChange = onChange, onScreen = { screen = it })
        }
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
                    NotePreview(text.parts.body, enabled = !readOnly, onToggle = { i -> text.toggleCheck(i) })
                } else {
                    NoteTitleField(text, readOnly = false, placeholder = stringResource(Res.string.title_hint))
                    NoteBodyBlocks(text, readOnly = false, placeholder = stringResource(Res.string.editor_hint), image = { _, _ -> })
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
                FormatPill(
                    state = text,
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
private fun NotePreview(body: String, enabled: Boolean, onToggle: (Int) -> Unit) {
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
                is NoteDoc.Image -> Unit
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
