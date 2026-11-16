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
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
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
import io.github.enricof64.eri.notes.sync.SyncCoordinator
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
)

/** ERI Note's screens on any platform: the list (search, folders, favorites) and the editor with its format pill. */
@Composable
fun NotesApp(env: NotesEnv) {
    var openId by remember { mutableStateOf<String?>(null) }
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
    Box(Modifier.fillMaxSize().background(BrainTheme.colors.bg)) {
        val id = openId
        if (id == null) NotesListScreen(env, onOpen = { openId = it }, onChange = onChange)
        else NoteEditorScreen(env, id, onChange = onChange, onClose = { openId = null })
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
private fun NotesListScreen(env: NotesEnv, onOpen: (String) -> Unit, onChange: () -> Unit) {
    val c = BrainTheme.colors
    val vm = rememberScreenViewModel(env, { NotesListViewModel(env.store, onChange, env.clock, env.newId) }, NotesListViewModel::class)
    val st by vm.state.collectAsState()
    val sync = env.sync?.status?.collectAsState()?.value
    var search by remember { mutableStateOf(env.devSearch.orEmpty()) }
    LaunchedEffect(search) { vm.search(search) }
    var creating by remember { mutableStateOf(false) }
    LaunchedEffect(creating) {
        if (creating) { onOpen(vm.newNote()); creating = false }
    }
    Box(Modifier.fillMaxSize()) {
        Column(Modifier.fillMaxSize().statusBarsPadding()) {
            Column(Modifier.padding(start = 20.dp, end = 20.dp, top = 12.dp)) {
                Text(stringResource(Res.string.app_title), style = BrainType.screenTitle, color = c.t1)
                Spacer(Modifier.height(2.dp))
                SyncLine(sync)
                Spacer(Modifier.height(12.dp))
                BrainSearchField(search, { search = it }, stringResource(Res.string.search_hint))
            }
            val allLabel = stringResource(Res.string.all_notes)
            val favLabel = stringResource(Res.string.favorites)
            val noFolderLabel = stringResource(Res.string.no_folder)
            LazyRow(
                Modifier.padding(top = 12.dp), contentPadding = PaddingValues(horizontal = 20.dp),
                horizontalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                val q = st.query
                item { Chip("$allLabel ${st.totalCount}", q.folder == null && !q.favoritesOnly) { vm.showFolder(null) } }
                if (st.favoriteCount > 0) item { Chip("$favLabel ${st.favoriteCount}", q.favoritesOnly) { vm.showFavorites() } }
                if (st.unfiledCount > 0 && st.folders.isNotEmpty()) item { Chip("$noFolderLabel ${st.unfiledCount}", q.folder == "") { vm.showFolder("") } }
                items(st.folders.filter { !it.path.contains('/') }) { f -> Chip("${f.path} ${f.count}", q.folder == f.path) { vm.showFolder(f.path) } }
            }
            if (st.loaded && st.notes.isEmpty()) {
                Box(Modifier.fillMaxWidth().height(320.dp), contentAlignment = Alignment.Center) {
                    Text(stringResource(if (search.isBlank()) Res.string.list_empty else Res.string.search_empty), style = BrainType.body, color = c.t3)
                }
            } else {
                val now = env.clock()
                LazyColumn(
                    Modifier.fillMaxSize(), contentPadding = PaddingValues(start = 16.dp, end = 16.dp, top = 12.dp, bottom = 110.dp),
                    verticalArrangement = Arrangement.spacedBy(10.dp),
                ) {
                    items(st.notes, key = { it.localId }) { n -> NoteCard(n, now) { onOpen(n.localId) } }
                }
            }
        }
        BrainButton(
            stringResource(Res.string.new_note), onClick = { creating = true }, icon = Icons.Rounded.Add, height = 52.dp,
            modifier = Modifier.align(Alignment.BottomEnd).navigationBarsPadding().padding(end = 20.dp, bottom = 20.dp)
                .shadow(14.dp, CircleShape, ambientColor = Color.Black.copy(alpha = 0.25f), spotColor = Color.Black.copy(alpha = 0.4f)),
        )
    }
}


@Composable
private fun SyncLine(sync: io.github.enricof64.eri.core.sync.SyncStatus?) {
    val c = BrainTheme.colors
    if (sync == null) return
    val text = when {
        sync.running -> stringResource(Res.string.syncing)
        sync.error != null -> stringResource(Res.string.sync_error, sync.error.orEmpty())
        sync.offline -> stringResource(Res.string.offline_hint)
        sync.conflicts > 0 -> stringResource(Res.string.sync_conflicts, sync.conflicts)
        sync.pending > 0 -> stringResource(Res.string.sync_pending, sync.pending)
        else -> stringResource(Res.string.save_synced)
    }
    Text(text, style = BrainType.mono.copy(fontSize = 11.5.sp), color = c.t3, maxLines = 2, overflow = TextOverflow.Ellipsis)
}

@Composable
private fun Chip(label: String, selected: Boolean, onClick: () -> Unit) {
    val c = BrainTheme.colors
    Box(
        Modifier.height(34.dp).clip(CircleShape)
            .then(if (selected) Modifier.background(c.t1) else Modifier.border(1.dp, c.line2, CircleShape))
            .clickable(role = Role.Button, onClick = onClick).padding(horizontal = 14.dp),
        contentAlignment = Alignment.Center,
    ) {
        Text(label, style = BrainType.label, color = if (selected) c.bg else c.t1, maxLines = 1)
    }
}

@Composable
private fun NoteCard(n: LocalNote, now: Long, onClick: () -> Unit) {
    val c = BrainTheme.colors
    val untitled = stringResource(Res.string.untitled)
    val scale = LocalNoteScale.current
    Column(
        Modifier.fillMaxWidth().clip(RoundedCornerShape(16.dp)).background(c.s1).border(1.dp, c.line, RoundedCornerShape(16.dp))
            .clickable(role = Role.Button, onClick = onClick).padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(4.dp),
    ) {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Text(n.title.ifBlank { untitled }, style = BrainType.cardTitle.copy(fontSize = 16.sp * scale), color = c.t1, maxLines = 1,
                overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f))
            if (n.conflict) Text(stringResource(Res.string.badge_conflict), style = BrainType.mono.copy(fontSize = 11.sp), color = c.t2)
            if (n.favorite) Icon(Icons.Rounded.Star, null, tint = c.t2, modifier = Modifier.size(16.dp))
        }
        val snippet = remember(n.content, n.title) { snippetOf(n) }
        if (snippet.isNotEmpty()) Text(snippet, style = BrainType.bodySmall.copy(fontSize = 14.sp * scale), color = c.t2, maxLines = 2, overflow = TextOverflow.Ellipsis)
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Text(age(n.modified, now), style = BrainType.mono.copy(fontSize = 11.sp), color = c.t3, maxLines = 1)
            if (n.category.isNotEmpty()) Text(n.category, style = BrainType.mono.copy(fontSize = 11.sp), color = c.t3, maxLines = 1, overflow = TextOverflow.Ellipsis)
        }
    }
}

@Composable
private fun age(modified: Long, now: Long): String {
    val s = (now - modified).coerceAtLeast(0)
    return when {
        s < 60 -> stringResource(Res.string.age_now)
        s < 3600 -> stringResource(Res.string.age_minutes, (s / 60).toInt())
        s < 86_400 -> stringResource(Res.string.age_hours, (s / 3600).toInt())
        s < 7 * 86_400 -> stringResource(Res.string.age_days, (s / 86_400).toInt())
        s < 30 * 86_400 -> stringResource(Res.string.age_weeks, (s / (7 * 86_400)).toInt())
        else -> stringResource(Res.string.age_months, (s / (30 * 86_400)).toInt())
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
    var confirmDelete by remember { mutableStateOf(false) }
    val note = st.note
    val readOnly = note?.readonly == true
    Box(Modifier.fillMaxSize().statusBarsPadding()) {
        Column(Modifier.fillMaxSize()) {
            Row(Modifier.fillMaxWidth().padding(horizontal = 8.dp, vertical = 4.dp), verticalAlignment = Alignment.CenterVertically) {
                IconButton(onClick = { vm.flush(); onClose() }, modifier = Modifier.size(44.dp)) {
                    Icon(Icons.AutoMirrored.Rounded.ArrowBack, stringResource(Res.string.back), tint = c.t1)
                }
                Spacer(Modifier.weight(1f))
                Text(saveLabel(note, st.save, env.sync?.status?.collectAsState()?.value?.running == true),
                    style = BrainType.mono.copy(fontSize = 11.sp), color = c.t3, maxLines = 1)
                if (note != null && !readOnly) {
                    IconButton(onClick = { vm.toggleFavorite() }, modifier = Modifier.size(44.dp)) {
                        Icon(if (note.favorite) Icons.Rounded.Star else Icons.Rounded.StarBorder,
                            stringResource(if (note.favorite) Res.string.favorite_remove else Res.string.favorite_add), tint = c.t1)
                    }
                    IconButton(onClick = { confirmDelete = true }, modifier = Modifier.size(44.dp)) {
                        Icon(Icons.Rounded.Delete, stringResource(Res.string.delete_note), tint = c.t1)
                    }
                }
            }
            if (note?.conflict == true) {
                Column(Modifier.padding(horizontal = 20.dp, vertical = 6.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    Text(stringResource(Res.string.conflict_banner), style = BrainType.bodySmall, color = c.t2)
                    BrainButton(stringResource(Res.string.conflict_resolve), onClick = vm::resolveConflict, filled = false, height = 34.dp)
                }
            }
            Column(Modifier.weight(1f).fillMaxWidth().verticalScroll(rememberScrollState()).padding(horizontal = 22.dp).padding(bottom = 140.dp)) {
                NoteTitleField(text, readOnly, stringResource(Res.string.title_hint))
                Spacer(Modifier.height(10.dp))
                NoteBodyBlocks(text, readOnly, stringResource(Res.string.editor_hint), image = { _, _ -> })
            }
        }
        if (!readOnly) {
            FormatPill(
                state = text,
                modifier = Modifier.align(Alignment.BottomCenter).imePadding().navigationBarsPadding().padding(start = 12.dp, end = 12.dp, bottom = 12.dp),
            )
        }
    }
    if (confirmDelete) {
        AlertDialog(
            onDismissRequest = { confirmDelete = false },
            title = { Text(stringResource(Res.string.delete_note)) },
            text = { Text(stringResource(Res.string.delete_note_text, note?.title.orEmpty())) },
            confirmButton = { TextButton(onClick = { confirmDelete = false; vm.delete(); onClose() }) { Text(stringResource(Res.string.delete)) } },
            dismissButton = { TextButton(onClick = { confirmDelete = false }) { Text(stringResource(Res.string.cancel)) } },
        )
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

/** The format pill: bold, headings and code (one menu), bullet list, checklist item. Acts where the cursor is. */
@Composable
fun FormatPill(state: NoteTextState, modifier: Modifier = Modifier) {
    val c = BrainTheme.colors
    var menu by remember { mutableStateOf(false) }
    Row(
        modifier.height(56.dp)
            .shadow(16.dp, CircleShape, ambientColor = Color.Black.copy(alpha = 0.25f), spotColor = Color.Black.copy(alpha = 0.4f))
            .clip(CircleShape).background(c.s1).border(1.dp, c.line2, CircleShape).padding(horizontal = 10.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(2.dp),
    ) {
        PillTool(Icons.Rounded.FormatBold, stringResource(Res.string.fmt_bold), state::bold)
        Box {
            PillTool(Icons.Rounded.Title, stringResource(Res.string.fmt_heading)) { menu = true }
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
        PillTool(Icons.AutoMirrored.Rounded.FormatListBulleted, stringResource(Res.string.fmt_bullet), state::bullet)
        PillTool(Icons.Rounded.CheckBox, stringResource(Res.string.fmt_checklist), state::checklist)
    }
}

@Composable
private fun MenuItem(label: org.jetbrains.compose.resources.StringResource, icon: ImageVector, onClick: () -> Unit) {
    DropdownMenuItem(text = { Text(stringResource(label)) }, leadingIcon = { Icon(icon, null) }, onClick = onClick)
}

@Composable
private fun PillTool(icon: ImageVector, label: String, onClick: () -> Unit) {
    val c = BrainTheme.colors
    Box(
        Modifier.size(44.dp).clip(CircleShape).clickable(role = Role.Button, onClick = onClick).semantics { contentDescription = label },
        contentAlignment = Alignment.Center,
    ) { Icon(icon, null, tint = c.t1, modifier = Modifier.size(22.dp)) }
}
