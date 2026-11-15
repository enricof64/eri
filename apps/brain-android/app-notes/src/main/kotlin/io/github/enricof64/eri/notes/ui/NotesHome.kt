package io.github.enricof64.eri.notes.ui

import android.text.format.DateUtils
import androidx.activity.compose.BackHandler
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.asPaddingValues
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.navigationBars
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBars
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.outlined.Notes
import androidx.compose.material.icons.automirrored.rounded.Notes
import androidx.compose.material.icons.outlined.CreateNewFolder
import androidx.compose.material.icons.outlined.Delete
import androidx.compose.material.icons.outlined.Folder
import androidx.compose.material.icons.outlined.FolderOff
import androidx.compose.material.icons.rounded.CallSplit
import androidx.compose.material.icons.rounded.CheckBox
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.CloudOff
import androidx.compose.material.icons.rounded.Delete
import androidx.compose.material.icons.rounded.Edit
import androidx.compose.material.icons.rounded.Folder
import androidx.compose.material.icons.rounded.FolderOff
import androidx.compose.material.icons.rounded.Menu
import androidx.compose.material.icons.rounded.Settings
import androidx.compose.material.icons.rounded.Star
import androidx.compose.material.icons.rounded.StarBorder
import androidx.compose.material.icons.rounded.StickyNote2
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.DrawerValue
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.ModalDrawerSheet
import androidx.compose.material3.ModalNavigationDrawer
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.VerticalDivider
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
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.shadow
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.RectangleShape
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalResources
import androidx.compose.ui.res.pluralStringResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.compose.LifecycleStartEffect
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import io.github.enricof64.eri.notes.NotesContainer
import io.github.enricof64.eri.notes.NotesPrefs
import io.github.enricof64.eri.notes.R
import io.github.enricof64.eri.notes.data.LocalNote
import io.github.enricof64.eri.notes.sync.SyncStatus
import io.github.enricof64.eri.shared.profile.Profile
import io.github.enricof64.eri.ui.account.AccountViewModel
import io.github.enricof64.eri.ui.account.WithTokenBanner
import io.github.enricof64.eri.ui.components.BrainSearchField
import io.github.enricof64.eri.ui.components.EriOrb
import io.github.enricof64.eri.ui.components.OrbMode
import io.github.enricof64.eri.ui.components.OrbStyle
import io.github.enricof64.eri.ui.components.Overline
import io.github.enricof64.eri.ui.theme.BrainFonts
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.launch
import java.time.DayOfWeek
import java.time.ZoneId
import java.time.temporal.WeekFields
import java.util.Locale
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
                NotesTrashScreen(trashVm, onBack = { trash = false })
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

// ── drawer ──────────────────────────────────────────────────────────────────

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
    val c = BrainTheme.colors
    val q = state.query
    ModalDrawerSheet(
        modifier = Modifier.width(296.dp),
        drawerShape = RectangleShape,
        drawerContainerColor = c.bg,
        windowInsets = WindowInsets(0),
    ) {
        Column(Modifier.fillMaxHeight().statusBarsPadding()) {
            Row(Modifier.padding(start = 20.dp, end = 20.dp, top = 14.dp, bottom = 14.dp), verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                EriOrb(size = 28.dp, mode = OrbMode.IDLE, style = OrbStyle.TopBar)
                Text(stringResource(R.string.app_name), style = BrainType.cardTitle.copy(fontSize = 18.sp, letterSpacing = (-0.3).sp), color = c.t1)
            }
            LazyColumn(Modifier.weight(1f).padding(horizontal = 10.dp)) {
                item {
                    DrawerRow(stringResource(R.string.all_notes), Icons.AutoMirrored.Outlined.Notes, Icons.AutoMirrored.Rounded.Notes,
                        state.totalCount, active = q.folder == null && !q.favoritesOnly, height = 48.dp) { onPick(DrawerPick.All) }
                }
                item {
                    DrawerRow(stringResource(R.string.favorites), Icons.Rounded.StarBorder, Icons.Rounded.Star,
                        state.favoriteCount, active = q.favoritesOnly, height = 48.dp) { onPick(DrawerPick.Favorites) }
                }
                item { Overline(stringResource(R.string.folders), Modifier.padding(start = 14.dp, top = 20.dp, bottom = 8.dp)) }
                item {
                    DrawerRow(stringResource(R.string.no_folder), Icons.Outlined.FolderOff, Icons.Rounded.FolderOff,
                        state.unfiledCount, active = q.folder == "") { onPick(DrawerPick.Folder("")) }
                }
                items(state.folders, key = { it.path }) { f ->
                    val depth = f.path.count { it == '/' }
                    DrawerRow(f.path.substringAfterLast('/'), Icons.Outlined.Folder, Icons.Rounded.Folder, f.count,
                        active = q.folder == f.path, indent = (depth * 16).dp) { onPick(DrawerPick.Folder(f.path)) }
                }
                item {
                    DrawerRow(stringResource(R.string.trash_title), Icons.Outlined.Delete, Icons.Rounded.Delete, null,
                        active = false) { onPick(DrawerPick.Trash) }
                }
                item {
                    Row(
                        Modifier.fillMaxWidth().height(46.dp).clip(RoundedCornerShape(14.dp)).clickable(role = Role.Button, onClick = onNewFolder)
                            .padding(horizontal = 14.dp),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(14.dp),
                    ) {
                        Icon(Icons.Outlined.CreateNewFolder, null, tint = c.t3, modifier = Modifier.size(21.dp))
                        Text(stringResource(R.string.new_folder), style = BrainType.body.copy(fontSize = 14.5.sp, fontWeight = FontWeight.Medium), color = c.t3)
                    }
                }
            }
            Box(Modifier.fillMaxWidth().height(1.dp).background(c.line))
            Row(
                Modifier.navigationBarsPadding().padding(start = 10.dp, end = 10.dp, top = 10.dp, bottom = 18.dp).fillMaxWidth().height(48.dp)
                    .clip(RoundedCornerShape(14.dp)).clickable(role = Role.Button, onClick = onSettings).padding(horizontal = 14.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(14.dp),
            ) {
                Icon(Icons.Rounded.Settings, null, tint = c.t2, modifier = Modifier.size(21.dp))
                Text(stringResource(R.string.settings), style = BrainType.body.copy(fontSize = 14.5.sp, fontWeight = FontWeight.Medium),
                    color = c.t1, modifier = Modifier.weight(1f))
                val (dot, label) = syncDot(status, online)
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    Box(Modifier.size(6.dp).clip(CircleShape).background(dot))
                    Text(label, style = BrainType.mono.copy(fontSize = 11.sp), color = c.t3)
                }
            }
        }
    }
}

/** The sync status as a data dot: aqua = in sync, amber = waiting / offline, rose = error. */
@Composable
private fun syncDot(status: SyncStatus, online: Boolean): Pair<Color, String> {
    val c = BrainTheme.colors
    return when {
        status.error != null -> c.rose to stringResource(R.string.sync_dot_error)
        !online || status.offline -> c.amber to stringResource(R.string.sync_dot_offline)
        status.pending > 0 -> c.amber to stringResource(R.string.sync_dot_pending)
        else -> c.aqua to stringResource(R.string.sync_dot_ok)
    }
}

@Composable
private fun DrawerRow(
    label: String,
    icon: ImageVector,
    activeIcon: ImageVector,
    /** null = no count (the trash: its size lives on the server). */
    count: Int?,
    active: Boolean,
    height: Dp = 46.dp,
    indent: Dp = 0.dp,
    onClick: () -> Unit,
) {
    val c = BrainTheme.colors
    Row(
        Modifier.fillMaxWidth().height(height).clip(RoundedCornerShape(14.dp))
            .background(if (active) c.s2 else Color.Transparent)
            .clickable(role = Role.Tab, onClick = onClick)
            .semantics { selected = active }
            .padding(start = 14.dp + indent, end = 14.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(14.dp),
    ) {
        Icon(if (active) activeIcon else icon, null, tint = if (active) c.t1 else c.t2, modifier = Modifier.size(21.dp))
        Text(label, style = BrainType.body.copy(fontSize = 14.5.sp, fontWeight = FontWeight.Medium), color = if (active) c.t1 else c.t2,
            maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f))
        if (count != null) Text(count.toString(), style = BrainType.mono.copy(fontSize = 11.5.sp), color = if (active) c.t1 else c.t3)
    }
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
    val c = BrainTheme.colors
    val q = state.query
    val title = when {
        q.favoritesOnly -> stringResource(R.string.favorites)
        q.folder == "" -> stringResource(R.string.no_folder)
        q.folder != null -> q.folder.substringAfterLast('/')
        else -> stringResource(R.string.all_notes)
    }
    val zone = remember { ZoneId.systemDefault() }
    val firstDay: DayOfWeek = remember { WeekFields.of(Locale.getDefault()).firstDayOfWeek }
    val groups = remember(state.notes, nowSeconds / 3600) { NoteGroups.group(state.notes, nowSeconds, zone, firstDay) }
    val thisWeek = stringResource(R.string.group_this_week)
    val year = remember(nowSeconds / 86400) { java.time.Instant.ofEpochSecond(nowSeconds).atZone(zone).year }
    val top = WindowInsets.statusBars.asPaddingValues().calculateTopPadding()
    val bottom = WindowInsets.navigationBars.asPaddingValues().calculateBottomPadding()
    Box(modifier.background(c.bg)) {
        LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(top = top, bottom = bottom + 110.dp)) {
            item {
                Row(Modifier.fillMaxWidth().height(56.dp).padding(horizontal = 8.dp), verticalAlignment = Alignment.CenterVertically) {
                    IconButton(onClick = onMenu) { Icon(Icons.Rounded.Menu, stringResource(R.string.menu), tint = c.t1, modifier = Modifier.size(23.dp)) }
                    Spacer(Modifier.weight(1f))
                    if (status.pending > 0 || !online) {
                        Icon(Icons.Rounded.CloudOff, stringResource(R.string.badge_unsynced), tint = c.t3, modifier = Modifier.padding(end = 6.dp).size(20.dp))
                    }
                    IconButton(onClick = onSettings) { Icon(Icons.Rounded.Settings, stringResource(R.string.settings), tint = c.t1, modifier = Modifier.size(22.dp)) }
                }
            }
            item {
                Column(Modifier.padding(start = 20.dp, end = 20.dp, top = 2.dp, bottom = 16.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                    Text(title, style = BrainType.screenTitle, color = c.t1, maxLines = 2, overflow = TextOverflow.Ellipsis)
                    Text(countLine(state.notes.size, status, online), style = BrainType.bodySmall.copy(fontSize = 13.5.sp), color = c.t2)
                }
            }
            item {
                Box(Modifier.padding(start = 16.dp, end = 16.dp, bottom = 8.dp)) {
                    BrainSearchField(q.text, onSearch, stringResource(R.string.search_hint))
                    if (q.text.isNotEmpty()) {
                        IconButton(onClick = { onSearch("") }, modifier = Modifier.align(Alignment.CenterEnd)) {
                            Icon(Icons.Rounded.Close, stringResource(R.string.clear_search), tint = c.t3, modifier = Modifier.size(20.dp))
                        }
                    }
                }
            }
            if (!online) {
                item {
                    Text(stringResource(R.string.offline_hint), style = BrainType.meta, color = c.t3,
                        modifier = Modifier.padding(horizontal = 22.dp, vertical = 4.dp))
                }
            }
            if (state.loaded && state.notes.isEmpty()) {
                item { EmptyList(searching = q.text.isNotBlank()) }
            }
            for (g in groups) {
                item(key = "g-" + g.period.toString()) {
                    val label = when (val p = g.period) {
                        NoteGroups.Period.ThisWeek -> thisWeek.uppercase()
                        is NoteGroups.Period.Month -> NoteGroups.monthLabel(p, year, LocalConfiguration.current.locales[0] ?: Locale.ROOT)
                    }
                    Overline(label, Modifier.padding(start = 20.dp, end = 20.dp, top = 16.dp, bottom = 10.dp))
                }
                items(g.notes, key = { it.localId }) { n ->
                    NoteCard(
                        n, selected = n.localId == selected, showFolder = q.folder == null, nowSeconds = nowSeconds,
                        onClick = { onOpen(n.localId) },
                        modifier = Modifier.padding(start = 16.dp, end = 16.dp, bottom = 8.dp),
                    )
                }
            }
        }
        NewNoteFab(onNew, Modifier.align(Alignment.BottomEnd).navigationBarsPadding().padding(end = 18.dp, bottom = 28.dp))
    }
}

@Composable
private fun countLine(count: Int, status: SyncStatus, online: Boolean): String {
    val notes = pluralStringResource(R.plurals.notes_count, count, count)
    val sync = when {
        status.running -> stringResource(R.string.count_syncing)
        status.error != null -> stringResource(R.string.count_error)
        !online -> stringResource(R.string.count_offline)
        status.pending > 0 -> stringResource(R.string.count_pending, status.pending)
        else -> stringResource(R.string.count_synced)
    }
    return "$notes · $sync"
}

@Composable
private fun EmptyList(searching: Boolean) {
    val c = BrainTheme.colors
    Column(Modifier.fillMaxWidth().padding(horizontal = 20.dp, vertical = 60.dp), horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Icon(Icons.Rounded.StickyNote2, null, tint = c.t3, modifier = Modifier.size(36.dp))
        Text(stringResource(if (searching) R.string.search_empty else R.string.list_empty),
            style = BrainType.body.copy(fontWeight = FontWeight.Medium), color = c.t2)
    }
}

/** «Nuova nota»: pill 56, filled t1, bottom-right. */
@Composable
internal fun NewNoteFab(onClick: () -> Unit, modifier: Modifier = Modifier) {
    val c = BrainTheme.colors
    Row(
        modifier.height(56.dp).shadow(14.dp, CircleShape, ambientColor = Color.Black, spotColor = Color.Black.copy(alpha = 0.5f))
            .clip(CircleShape).background(c.t1).clickable(role = Role.Button, onClick = onClick)
            .padding(start = 18.dp, end = 22.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        Icon(Icons.Rounded.Edit, null, tint = c.bg, modifier = Modifier.size(22.dp))
        Text(stringResource(R.string.new_note), style = BrainType.body.copy(fontWeight = FontWeight.SemiBold), color = c.bg)
    }
}

/** Note card: radius 20, `line` border; title (+ amber star), 2-line preview, date · folder chip · checklist chip. */
@Composable
internal fun NoteCard(n: LocalNote, selected: Boolean, showFolder: Boolean, nowSeconds: Long, onClick: () -> Unit, modifier: Modifier = Modifier) {
    val c = BrainTheme.colors
    val scale = LocalNoteScale.current
    val untitled = stringResource(R.string.untitled)
    val snippet = remember(n.content, n.title) { snippetOf(n) }
    val progress = remember(n.content) { Checklists.progress(n.content) }
    val shape = RoundedCornerShape(20.dp)
    Column(
        modifier.fillMaxWidth().clip(shape).background(if (selected) c.s2 else c.s1)
            .border(1.dp, if (selected) c.line2 else c.line, shape)
            .clickable(onClick = onClick).padding(horizontal = 16.dp, vertical = 14.dp),
        verticalArrangement = Arrangement.spacedBy(6.dp),
    ) {
        Row(verticalAlignment = Alignment.Top, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Text(n.title.ifBlank { untitled }, style = BrainType.cardTitle.copy(fontSize = 15.5.sp * scale, lineHeight = 20.sp * scale, letterSpacing = (-0.2).sp),
                color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f))
            if (n.favorite) Icon(Icons.Rounded.Star, stringResource(R.string.favorites), tint = c.amber, modifier = Modifier.size(17.dp))
        }
        if (snippet.isNotBlank()) {
            Text(snippet, style = BrainType.bodySmall.copy(fontSize = 13.5.sp * scale, lineHeight = 19.6.sp * scale), color = c.t2,
                maxLines = 2, overflow = TextOverflow.Ellipsis)
        }
        Row(Modifier.padding(top = 4.dp), horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
            Text(cardDate(n.modified, nowSeconds), style = BrainType.mono.copy(fontSize = 11.5.sp), color = c.t3, maxLines = 1)
            if (showFolder && n.category.isNotEmpty()) MiniChip(n.category.substringAfterLast('/'), Icons.Rounded.Folder, mono = false)
            progress?.let { (d, t) -> MiniChip("$d/$t", Icons.Rounded.CheckBox, mono = true) }
            Spacer(Modifier.weight(1f))
            if (n.conflict) MiniChip(stringResource(R.string.badge_conflict), Icons.Rounded.CallSplit, mono = false, tint = c.rose)
            else if (n.dirty) {
                val d = stringResource(R.string.badge_unsynced)
                Icon(Icons.Rounded.CloudOff, d, tint = c.t3, modifier = Modifier.size(15.dp).semantics { contentDescription = d })
            }
        }
    }
}

/** s2 chip, 22 high: folder (Geist) or checklist progress (Mono). */
@Composable
private fun MiniChip(text: String, icon: ImageVector, mono: Boolean, tint: Color = BrainTheme.colors.t2) {
    val c = BrainTheme.colors
    Row(
        Modifier.height(22.dp).clip(CircleShape).background(c.s2).padding(horizontal = 8.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(4.dp),
    ) {
        Icon(icon, null, tint = tint, modifier = Modifier.size(14.dp))
        Text(text, style = (if (mono) BrainType.mono else BrainType.label).copy(fontSize = 11.5.sp, lineHeight = 12.sp), color = tint,
            maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.widthIn(max = 140.dp))
    }
}

/** «adesso», «3 ore fa», «2 giorni fa» for the last week; then «6 ott» (+ year when not this year). */
@Composable
internal fun cardDate(modified: Long, nowSeconds: Long): String {
    val zone = remember { ZoneId.systemDefault() }
    val days = NoteGroups.daysAgo(modified, nowSeconds, zone)
    if (days in 0..6) {
        val unit = if (days == 0L) DateUtils.MINUTE_IN_MILLIS else DateUtils.DAY_IN_MILLIS
        return DateUtils.getRelativeTimeSpanString(modified * 1000, nowSeconds * 1000, unit).toString()
    }
    val locale = (LocalConfiguration.current.locales[0] ?: Locale.ROOT)
    val then = java.time.Instant.ofEpochSecond(modified).atZone(zone)
    val sameYear = then.year == java.time.Instant.ofEpochSecond(nowSeconds).atZone(zone).year
    val pattern = android.text.format.DateFormat.getBestDateTimePattern(locale, if (sameYear) "dMMM" else "dMMMy")
    return java.time.format.DateTimeFormatter.ofPattern(pattern, locale).format(then).replace(".", "")
}

/** The text under the title: the note without its first line, Markdown marks dropped. */
internal fun snippetOf(n: LocalNote): String {
    val lines = n.content.lines().map { it.trim() }.filter { it.isNotEmpty() }
    val rest = if (lines.isNotEmpty() && io.github.enricof64.eri.notes.sync.NoteTitles.fromContent(lines.first()) == n.title) lines.drop(1) else lines
    return rest.filterNot { it.startsWith("![") }.take(4)
        .joinToString(" · ") { it.replace(Regex("""^(#{1,6}\s+|[-*+]\s+\[[ xX]]\s+|[-*+]\s+|>\s*)"""), "").replace(Regex("""[*_`]+"""), "") }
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
