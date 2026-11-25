package io.github.enricof64.eri.notes.ui

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.outlined.Notes
import androidx.compose.material.icons.automirrored.rounded.Notes
import androidx.compose.material.icons.outlined.Folder
import androidx.compose.material.icons.rounded.Folder
import androidx.compose.material.icons.rounded.Settings
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.DrawerValue
import androidx.compose.material3.ModalNavigationDrawer
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.VerticalDivider
import androidx.compose.material3.rememberDrawerState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.setValue
import androidx.compose.runtime.getValue
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalResources
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.compose.LifecycleStartEffect
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import io.github.enricof64.eri.notes.NotesContainer
import io.github.enricof64.eri.notes.NotesPrefs
import io.github.enricof64.eri.notes.R
import io.github.enricof64.eri.notes.sync.SyncStatus
import io.github.enricof64.eri.shared.profile.Profile
import io.github.enricof64.eri.ui.account.AccountViewModel
import io.github.enricof64.eri.ui.account.WithTokenBanner
import io.github.enricof64.eri.ui.components.EriOrb
import io.github.enricof64.eri.ui.components.OrbMode
import io.github.enricof64.eri.ui.components.OrbStyle
import io.github.enricof64.eri.ui.theme.BrainFonts
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.launch
import java.util.UUID

private fun nowSeconds() = System.currentTimeMillis() / 1000

/**
 * The app once a profile exists (redesign v1): the list (search, folders,
 * favorites, grouped by period) and the editor — side by side on a wide
 * screen (unfolded foldable, tablet), one at a time on a phone.
 */
@Composable
fun NotesHome(
    app: NotesContainer,
    profile: Profile,
    account: AccountViewModel,
    assistantName: String,
    shareRequests: StateFlow<String?>,
    onShareHandled: () -> Unit,
) {
    val pid = profile.id
    val notes = remember(pid) { app.notesFor(pid) }
    val onLocalChange = remember(pid) { { app.afterLocalChange(pid) } }
    val list = viewModel(key = "list-$pid") {
        NotesListViewModel(notes.store, onLocalChange, ::nowSeconds) { UUID.randomUUID().toString() }
    }
    val ls by list.state.collectAsStateWithLifecycle()
    val status by notes.sync.status.collectAsStateWithLifecycle()
    val online by app.reachability.onlineFlow.collectAsStateWithLifecycle()
    var selected by rememberSaveable(pid) { mutableStateOf<String?>(null) }
    var settings by rememberSaveable { mutableStateOf(false) }
    // «Cestino» (SPEC §74.5): Nextcloud's trash bin, notes only
    var trash by rememberSaveable { mutableStateOf(false) }
    val trashVm = viewModel(key = "trash-$pid") {
        NotesTrashViewModel(io.github.enricof64.eri.notes.sync.ApiNotesRemote(app.repository, pid), { notes.sync.syncNow(force = true) })
    }
    var newFolder by remember { mutableStateOf(false) }
    val drawer = rememberDrawerState(DrawerValue.Closed)
    val scope = rememberCoroutineScope()
    val snackbar = remember { SnackbarHostState() }
    val resources = LocalResources.current
    val context = LocalContext.current
    val listHidden by NotesPrefs.listHidden(context).collectAsStateWithLifecycle()

    // Foreground: pull what changed elsewhere, push what is waiting.
    LifecycleStartEffect(pid) {
        val job = app.scope.launch { notes.sync.syncNow() }
        onStopOrDispose { job.cancel() }
    }
    // Network back (the family's shared rule): sync. A server that failed is retried after its back-off.
    LaunchedEffect(online) {
        if (online) notes.sync.syncNow()
        else while (true) {
            delay(15_000)
            app.reachability.publish()
        }
    }
    LaunchedEffect(pid) {
        notes.sync.conflictsMade.collect { ids ->
            snackbar.showSnackbar(resources.getQuantityString(R.plurals.conflicts_made, ids.size, ids.size))
        }
    }
    val share by shareRequests.collectAsStateWithLifecycle()
    LaunchedEffect(share) {
        val text = share ?: return@LaunchedEffect
        selected = list.newNote(text)
        settings = false
        onShareHandled()
    }

    // SPEC §185: a widget «+»/row or a notification asked for a note
    val request by io.github.enricof64.eri.notes.NoteRequests.pending.collectAsStateWithLifecycle()
    LaunchedEffect(request, pid) {
        val r = io.github.enricof64.eri.notes.NoteRequests.take() ?: return@LaunchedEffect
        when (r) {
            io.github.enricof64.eri.notes.NoteRequest.New -> selected = list.newNote()
            is io.github.enricof64.eri.notes.NoteRequest.Local -> selected = r.localId
            is io.github.enricof64.eri.notes.NoteRequest.Remote -> notes.store.byRemoteId(r.remoteId)?.let { selected = it.localId }
        }
        settings = false
        trash = false
    }

    fun newNote(category: String? = null) = scope.launch { selected = list.newNote(category = category); settings = false }

    BackHandler(enabled = settings) { settings = false }
    BackHandler(enabled = trash && !settings) { trash = false }
    BackHandler(enabled = drawer.isOpen) { scope.launch { drawer.close() } }

    ModalNavigationDrawer(
        drawerState = drawer,
        scrimColor = Color.Black.copy(alpha = 0.45f),
        drawerContent = {
            NotesDrawer(ls, status, online, onPick = { pick ->
                when (pick) {
                    DrawerPick.All -> list.showFolder(null)
                    DrawerPick.Favorites -> list.showFavorites()
                    is DrawerPick.Folder -> list.showFolder(pick.path)
                    DrawerPick.Trash -> { trash = true }
                }
                if (pick != DrawerPick.Trash) trash = false
                list.search("")
                settings = false
                scope.launch { drawer.close() }
            }, onNewFolder = {
                newFolder = true
                scope.launch { drawer.close() }
            }, onSettings = {
                settings = true
                scope.launch { drawer.close() }
            })
        },
    ) {
        // The server rejected the token (401 anywhere): say so and offer the fix, instead of failing silently.
        WithTokenBanner(account) {
        Box(Modifier.fillMaxSize().background(BrainTheme.colors.bg)) {
            if (settings) {
                SettingsScreen(app, profile, account, notes.sync, status, online, onBack = { settings = false })
            } else if (trash) {
                TrashScreen(trashVm, nowSeconds(), onBack = { trash = false })
            } else {
                BoxWithConstraints(Modifier.fillMaxSize()) {
                    val wide = maxWidth >= 600.dp
                    val listWidth = (maxWidth * 0.4f).coerceIn(320.dp, 440.dp)
                    val listPane: @Composable (Modifier) -> Unit = { m ->
                        NoteListScreen(
                            state = ls,
                            status = status,
                            online = online,
                            selected = selected.takeIf { wide },
                            nowSeconds = nowSeconds(),
                            onSearch = list::search,
                            onOpen = { selected = it },
                            onNew = { newNote() },
                            onMenu = { scope.launch { drawer.open() } },
                            onSettings = { settings = true },
                            modifier = m,
                        )
                    }
                    // Focus mode (wide only): the open note alone, full width; the choice is remembered.
                    val focus = wide && selected != null && listHidden == true
                    val editorPane: @Composable (String, Modifier) -> Unit = { id, m ->
                        NoteEditorPane(
                            app = app,
                            profile = profile,
                            localId = id,
                            status = status,
                            online = online,
                            assistantName = assistantName,
                            folders = ls.folders.map { it.path },
                            showBack = !wide,
                            listToggle = if (wide) ListToggle(hidden = focus) { NotesPrefs.setListHidden(context, !focus) } else null,
                            onClose = { if (selected == id) selected = null },
                            modifier = m,
                        )
                    }
                    if (wide) {
                        // Back in focus mode brings the list back (instead of leaving the app).
                        BackHandler(enabled = focus) { NotesPrefs.setListHidden(context, false) }
                        Row(Modifier.fillMaxSize()) {
                            if (!focus) {
                                listPane(Modifier.width(listWidth).fillMaxHeight())
                                VerticalDivider(color = BrainTheme.colors.line)
                            }
                            val id = selected
                            if (id != null) editorPane(id, Modifier.weight(1f).fillMaxHeight())
                            else EmptyEditor(Modifier.weight(1f).fillMaxHeight())
                        }
                    } else {
                        val id = selected
                        if (id != null) {
                            BackHandler { selected = null }
                            editorPane(id, Modifier.fillMaxSize())
                        } else listPane(Modifier.fillMaxSize())
                    }
                }
            }
            SnackbarHost(snackbar, Modifier.align(Alignment.BottomCenter).navigationBarsPadding().padding(bottom = 88.dp))
        }
        }
    }

    if (newFolder) {
        FolderDialog(
            title = stringResource(R.string.new_folder),
            initial = "",
            folders = emptyList(),
            confirm = stringResource(R.string.new_folder_create),
            onDismiss = { newFolder = false },
            onSave = { name ->
                newFolder = false
                val path = cleanFolder(name)
                if (path.isNotEmpty()) {
                    // A folder on Nextcloud Notes is a note's category: the new folder starts with a new note in it.
                    list.showFolder(path)
                    newNote(category = path)
                }
            },
        )
    }
}

/** «A / B/ » → «A/B»: no empty, «.» or «..» segments (the server refuses them). */
internal fun cleanFolder(name: String): String =
    name.split('/').map { it.trim() }.filter { it.isNotEmpty() && it != "." && it != ".." }.joinToString("/")

internal sealed interface DrawerPick {
    data object All : DrawerPick
    data object Favorites : DrawerPick
    data class Folder(val path: String) : DrawerPick
    data object Trash : DrawerPick
}

// ── drawer and list: the shared screens (:core:notes, SPEC §504), with Android's reachability and its two-pane selection ──

/** Drawer (296 dp): orb + app name, all / favorites, CARTELLE, «Nuova cartella», Settings with the sync dot. */
@Composable
internal fun NotesDrawer(
    state: ListState,
    status: SyncStatus,
    online: Boolean,
    onPick: (DrawerPick) -> Unit,
    onNewFolder: () -> Unit,
    onSettings: () -> Unit,
) {
    NotesDrawerContent(
        state = state,
        status = status,
        onPick = { choice ->
            when (choice) {
                DrawerChoice.All -> onPick(DrawerPick.All)
                DrawerChoice.Favorites -> onPick(DrawerPick.Favorites)
                is DrawerChoice.Folder -> onPick(DrawerPick.Folder(choice.path))
                DrawerChoice.Trash -> onPick(DrawerPick.Trash)
                DrawerChoice.Settings -> onSettings()
            }
        },
        onNewFolder = onNewFolder,
        trash = true,
        settings = true,
        online = online,
        title = stringResource(R.string.app_name),
        orb = { EriOrb(size = 28.dp, mode = OrbMode.IDLE, style = OrbStyle.TopBar) },
    )
}

// ── list ────────────────────────────────────────────────────────────────────

/** The list: top bar (☰, ⚙), folder title + count, search pill, notes grouped by period, «Nuova nota». */
@Composable
internal fun NoteListScreen(
    state: ListState,
    status: SyncStatus,
    online: Boolean,
    selected: String?,
    nowSeconds: Long,
    onSearch: (String) -> Unit,
    onOpen: (String) -> Unit,
    onNew: () -> Unit,
    onMenu: () -> Unit,
    onSettings: () -> Unit,
    modifier: Modifier = Modifier,
) {
    NotesListContent(
        state = state, status = status, now = nowSeconds, dates = remember { AndroidNoteDates(relativeByCalendarDay = true) },
        onSearch = onSearch, onOpen = onOpen, onNew = onNew, onMenu = onMenu, onSettings = onSettings, modifier = modifier,
        online = online, selected = selected, scrollUnderBars = true, justNowSeconds = 0,
    )
}

/** «adesso», «3 ore fa», «2 giorni fa» for the last week; then «6 ott» (+ year when not this year). */
@Composable
internal fun cardDate(modified: Long, nowSeconds: Long): String {
    val dates = remember { AndroidNoteDates(relativeByCalendarDay = true) }
    return NotePeriods.cardDate(modified, nowSeconds, dates, justNow = "", justNowSeconds = 0)
}

@Composable
private fun EmptyEditor(modifier: Modifier) {
    val c = BrainTheme.colors
    Box(modifier.background(c.bg), contentAlignment = Alignment.Center) {
        Column(horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(12.dp)) {
            EriOrb(size = 52.dp, mode = OrbMode.IDLE, style = OrbStyle.Status)
            Text(stringResource(R.string.select_note), style = BrainType.body, color = c.t2)
        }
    }
}

/** Move to / create a folder: a name (sub-folders with /) and the folders already there as chips. */
@OptIn(ExperimentalLayoutApi::class)
@Composable
internal fun FolderDialog(
    title: String,
    initial: String,
    folders: List<String>,
    confirm: String,
    onDismiss: () -> Unit,
    onSave: (String) -> Unit,
) {
    val c = BrainTheme.colors
    var value by remember { mutableStateOf(initial) }
    AlertDialog(
        onDismissRequest = onDismiss,
        containerColor = c.s1,
        title = { Text(title, style = BrainType.cardTitle.copy(fontSize = 19.sp), color = c.t1) },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                OutlinedTextField(value = value, onValueChange = { value = it }, singleLine = true,
                    label = { Text(stringResource(R.string.folder_name)) }, modifier = Modifier.fillMaxWidth())
                Text(stringResource(R.string.folder_help), style = BrainType.meta, color = c.t3)
                if (folders.isNotEmpty()) {
                    FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                        for (f in folders.take(12)) {
                            io.github.enricof64.eri.ui.components.BrainChip(f, selected = value == f, onClick = { value = f }, icon = Icons.Outlined.Folder)
                        }
                    }
                }
            }
        },
        confirmButton = { TextButton(onClick = { onSave(value) }) { Text(confirm, color = c.t1, fontFamily = BrainFonts.Geist, fontWeight = FontWeight.SemiBold) } },
        dismissButton = { TextButton(onClick = onDismiss) { Text(stringResource(R.string.cancel), color = c.t2) } },
    )
}
