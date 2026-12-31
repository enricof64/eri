// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.notes.ui

import io.github.enricof64.eri.ui.theme.Radii
import io.github.enricof64.eri.ui.theme.BrainFontSize
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.asPaddingValues
import androidx.compose.foundation.layout.navigationBars
import androidx.compose.foundation.layout.statusBars
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.outlined.Notes
import androidx.compose.material.icons.automirrored.outlined.MenuBook
import androidx.compose.material.icons.automirrored.rounded.MenuBook
import androidx.compose.material.icons.automirrored.rounded.Notes
import androidx.compose.material.icons.outlined.CreateNewFolder
import androidx.compose.material.icons.outlined.Delete
import androidx.compose.material.icons.outlined.Folder
import androidx.compose.material.icons.rounded.Delete
import androidx.compose.material.icons.rounded.Settings
import androidx.compose.material.icons.outlined.FolderOff
import androidx.compose.material.icons.rounded.CallSplit
import androidx.compose.material.icons.rounded.CheckBox
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.CloudOff
import androidx.compose.material.icons.rounded.Edit
import androidx.compose.material.icons.rounded.Folder
import androidx.compose.material.icons.rounded.FolderOff
import androidx.compose.material.icons.rounded.Menu
import androidx.compose.material.icons.rounded.Star
import androidx.compose.material.icons.rounded.StarBorder
import androidx.compose.material.icons.rounded.StickyNote2
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.ModalDrawerSheet
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.shadow
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.RectangleShape
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.github.enricof64.eri.core.sync.SyncStatus
import io.github.enricof64.eri.notes.data.LocalNote
import io.github.enricof64.eri.notes.resources.*
import io.github.enricof64.eri.ui.components.BrainSearchField
import io.github.enricof64.eri.ui.components.Overline
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.wiki.ui.wikiSectionTitle
import org.jetbrains.compose.resources.pluralStringResource
import org.jetbrains.compose.resources.stringResource

sealed interface DrawerChoice {
    data object All : DrawerChoice
    data object Favorites : DrawerChoice
    data class Folder(val path: String) : DrawerChoice
    data object Trash : DrawerChoice
    data object Settings : DrawerChoice
    data object Wiki : DrawerChoice
}

/** Drawer (296 dp): app name, all / favorites, FOLDERS, «New folder». Android and iOS draw this one (SPEC §504). */
@Composable
fun NotesDrawerContent(
    state: ListState,
    status: SyncStatus?,
    onPick: (DrawerChoice) -> Unit,
    onNewFolder: () -> Unit,
    trash: Boolean,
    settings: Boolean,
    /** Show the «Wiki» row (the server has the native wiki on, SPEC §806). */
    wiki: Boolean = false,
    /** The family's reachability rule (Android); false also paints the sync dot as offline. */
    online: Boolean = true,
    /** The name above the list; null = «ERI Note». */
    title: String? = null,
    /** The ERI orb before the name (Android has it). */
    orb: (@Composable () -> Unit)? = null,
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
                horizontalArrangement = if (orb != null) Arrangement.spacedBy(10.dp) else Arrangement.Start) {
                orb?.invoke()
                Text(title ?: stringResource(Res.string.app_title), style = BrainType.cardTitle.copy(fontSize = BrainFontSize.s18, letterSpacing = (-0.3).sp), color = c.t1)
            }
            LazyColumn(Modifier.weight(1f).padding(horizontal = 10.dp)) {
                item {
                    DrawerRow(stringResource(Res.string.all_notes), Icons.AutoMirrored.Outlined.Notes, Icons.AutoMirrored.Rounded.Notes,
                        state.totalCount, active = q.folder == null && !q.favoritesOnly, height = 48.dp) { onPick(DrawerChoice.All) }
                }
                item {
                    DrawerRow(stringResource(Res.string.favorites), Icons.Rounded.StarBorder, Icons.Rounded.Star,
                        state.favoriteCount, active = q.favoritesOnly, height = 48.dp) { onPick(DrawerChoice.Favorites) }
                }
                item { Overline(stringResource(Res.string.folders), Modifier.padding(start = 14.dp, top = 20.dp, bottom = 8.dp)) }
                item {
                    DrawerRow(stringResource(Res.string.no_folder), Icons.Outlined.FolderOff, Icons.Rounded.FolderOff,
                        state.unfiledCount, active = q.folder == "") { onPick(DrawerChoice.Folder("")) }
                }
                items(state.folders, key = { it.path }) { f ->
                    val depth = f.path.count { it == '/' }
                    DrawerRow(f.path.substringAfterLast('/'), Icons.Outlined.Folder, Icons.Rounded.Folder, f.count,
                        active = q.folder == f.path, indent = (depth * 16).dp) { onPick(DrawerChoice.Folder(f.path)) }
                }
                if (wiki) item {
                    DrawerRow(wikiSectionTitle(), Icons.AutoMirrored.Outlined.MenuBook, Icons.AutoMirrored.Rounded.MenuBook, null, active = false) { onPick(DrawerChoice.Wiki) }
                }
                if (trash) item {
                    DrawerRow(stringResource(Res.string.trash_title), Icons.Outlined.Delete, Icons.Rounded.Delete, null, active = false) { onPick(DrawerChoice.Trash) }
                }
                item {
                    Row(
                        Modifier.fillMaxWidth().height(46.dp).clip(RoundedCornerShape(Radii.row)).clickable(role = Role.Button, onClick = onNewFolder)
                            .padding(horizontal = 14.dp),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(14.dp),
                    ) {
                        Icon(Icons.Outlined.CreateNewFolder, null, tint = c.t3, modifier = Modifier.size(21.dp))
                        Text(stringResource(Res.string.new_folder), style = BrainType.body.copy(fontSize = BrainFontSize.s14_5, fontWeight = FontWeight.Medium), color = c.t3)
                    }
                }
            }
            Box(Modifier.fillMaxWidth().height(1.dp).background(c.line))
            Row(
                Modifier.navigationBarsPadding().padding(start = 10.dp, end = 10.dp, top = 10.dp, bottom = 18.dp).fillMaxWidth().height(48.dp)
                    .clip(RoundedCornerShape(Radii.row)).clickable(enabled = settings, role = Role.Button) { onPick(DrawerChoice.Settings) }.padding(horizontal = 14.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(14.dp),
            ) {
                if (settings) {
                    Icon(Icons.Rounded.Settings, null, tint = c.t2, modifier = Modifier.size(21.dp))
                    Text(stringResource(Res.string.settings), style = BrainType.body.copy(fontSize = BrainFontSize.s14_5, fontWeight = FontWeight.Medium), color = c.t1, modifier = Modifier.weight(1f))
                } else Spacer(Modifier.weight(1f))
                val (dot, label) = syncDot(status, online)
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    Box(Modifier.size(6.dp).clip(CircleShape).background(dot))
                    Text(label, style = BrainType.mono.copy(fontSize = BrainFontSize.s11), color = c.t3)
                }
            }
        }
    }
}

/** The sync status as a data dot: aqua = in sync, amber = waiting / offline, rose = error. */
@Composable
private fun syncDot(status: SyncStatus?, online: Boolean): Pair<Color, String> {
    val c = BrainTheme.colors
    return when {
        status == null -> c.t3 to stringResource(Res.string.sync_dot_offline)
        status.error != null -> c.rose to stringResource(Res.string.sync_dot_error)
        !online || status.offline -> c.amber to stringResource(Res.string.sync_dot_offline)
        status.pending > 0 -> c.amber to stringResource(Res.string.sync_dot_pending)
        else -> c.aqua to stringResource(Res.string.sync_dot_ok)
    }
}

@Composable
private fun DrawerRow(
    label: String,
    icon: ImageVector,
    activeIcon: ImageVector,
    count: Int?,
    active: Boolean,
    height: Dp = 46.dp,
    indent: Dp = 0.dp,
    onClick: () -> Unit,
) {
    val c = BrainTheme.colors
    Row(
        Modifier.fillMaxWidth().height(height).clip(RoundedCornerShape(Radii.row))
            .background(if (active) c.s2 else Color.Transparent)
            .clickable(role = Role.Tab, onClick = onClick)
            .semantics { selected = active }
            .padding(start = 14.dp + indent, end = 14.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(14.dp),
    ) {
        Icon(if (active) activeIcon else icon, null, tint = if (active) c.t1 else c.t2, modifier = Modifier.size(21.dp))
        Text(label, style = BrainType.body.copy(fontSize = BrainFontSize.s14_5, fontWeight = FontWeight.Medium), color = if (active) c.t1 else c.t2,
            maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f))
        if (count != null) Text(count.toString(), style = BrainType.mono.copy(fontSize = BrainFontSize.s11_5), color = if (active) c.t1 else c.t3)
    }
}

/** The list: top bar (menu), folder title + count line, search pill, notes grouped by period, «New note». */
@Composable
fun NotesListContent(
    state: ListState,
    status: SyncStatus?,
    now: Long,
    dates: NoteDates,
    onSearch: (String) -> Unit,
    onOpen: (String) -> Unit,
    onNew: () -> Unit,
    onMenu: () -> Unit,
    /** The gear next to the cloud (Android has it; the drawer has the same entry). Null = no settings page. */
    onSettings: (() -> Unit)? = null,
    modifier: Modifier = Modifier,
    /** The family's reachability rule (Android); null = what the last sync saw ([SyncStatus.offline]). */
    online: Boolean? = null,
    /** The open note in a two-pane layout (wide screens): its card is drawn selected. */
    selected: String? = null,
    /** Content scrolls under the status and navigation bars (Android, edge-to-edge) instead of stopping below the status bar. */
    scrollUnderBars: Boolean = false,
    /** Under that many seconds since a note changed its date says «now»; Android passes 0 (it says «0 minutes ago»). */
    justNowSeconds: Long = 60,
) {
    val c = BrainTheme.colors
    val q = state.query
    val title = when {
        q.favoritesOnly -> stringResource(Res.string.favorites)
        q.folder == "" -> stringResource(Res.string.no_folder)
        q.folder != null -> q.folder!!.substringAfterLast('/')
        else -> stringResource(Res.string.all_notes)
    }
    val groups = remember(state.notes, now / 3600) { NotePeriods.group(state.notes, now, dates) }
    val thisWeek = stringResource(Res.string.group_this_week)
    val year = remember(now / 86_400) { dates.year(now) }
    val offline = !(online ?: (status?.offline != true))
    val top = WindowInsets.statusBars.asPaddingValues().calculateTopPadding()
    val bottom = WindowInsets.navigationBars.asPaddingValues().calculateBottomPadding()
    Box(modifier.fillMaxSize().background(c.bg)) {
        LazyColumn(
            if (scrollUnderBars) Modifier.fillMaxSize() else Modifier.fillMaxSize().statusBarsPadding(),
            contentPadding = if (scrollUnderBars) PaddingValues(top = top, bottom = bottom + 110.dp) else PaddingValues(bottom = 130.dp),
        ) {
            item {
                Row(Modifier.fillMaxWidth().height(56.dp).padding(horizontal = 8.dp), verticalAlignment = Alignment.CenterVertically) {
                    IconButton(onClick = onMenu) { Icon(Icons.Rounded.Menu, stringResource(Res.string.menu), tint = c.t1, modifier = Modifier.size(23.dp)) }
                    Spacer(Modifier.weight(1f))
                    if ((status?.pending ?: 0) > 0 || offline) {
                        Icon(Icons.Rounded.CloudOff, stringResource(Res.string.badge_unsynced), tint = c.t3, modifier = Modifier.padding(end = if (onSettings != null) 6.dp else 14.dp).size(20.dp))
                    }
                    if (onSettings != null) IconButton(onClick = onSettings) {
                        Icon(Icons.Rounded.Settings, stringResource(Res.string.settings), tint = c.t1, modifier = Modifier.size(22.dp))
                    }
                }
            }
            item {
                Column(Modifier.padding(start = 20.dp, end = 20.dp, top = 2.dp, bottom = 16.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                    Text(title, style = BrainType.screenTitle, color = c.t1, maxLines = 2, overflow = TextOverflow.Ellipsis)
                    Text(countLine(state.notes.size, status, offline), style = BrainType.bodySmall.copy(fontSize = BrainFontSize.s13_5), color = c.t2)
                }
            }
            item {
                Box(Modifier.padding(start = 16.dp, end = 16.dp, bottom = 8.dp)) {
                    BrainSearchField(q.text, onSearch, stringResource(Res.string.search_hint))
                    if (q.text.isNotEmpty()) {
                        IconButton(onClick = { onSearch("") }, modifier = Modifier.align(Alignment.CenterEnd)) {
                            Icon(Icons.Rounded.Close, stringResource(Res.string.clear_search), tint = c.t3, modifier = Modifier.size(20.dp))
                        }
                    }
                }
            }
            if (offline) {
                item {
                    Text(stringResource(Res.string.offline_hint), style = BrainType.meta, color = c.t3, modifier = Modifier.padding(horizontal = 22.dp, vertical = 4.dp))
                }
            }
            if (state.loaded && state.notes.isEmpty()) item { EmptyList(searching = q.text.isNotBlank()) }
            for (g in groups) {
                item(key = "g-" + g.period.toString()) {
                    val label = when (val p = g.period) {
                        NotePeriods.Period.ThisWeek -> thisWeek.uppercase()
                        is NotePeriods.Period.Month -> NotePeriods.monthLabel(p, year, dates)
                    }
                    Overline(label, Modifier.padding(start = 20.dp, end = 20.dp, top = 16.dp, bottom = 10.dp))
                }
                items(g.notes, key = { it.localId }) { n ->
                    NoteCardV2(n, selected = n.localId == selected, showFolder = q.folder == null, now = now, dates = dates, justNowSeconds = justNowSeconds, onClick = { onOpen(n.localId) },
                        modifier = Modifier.padding(start = 16.dp, end = 16.dp, bottom = 8.dp))
                }
            }
        }
        NewNoteFab(onNew, Modifier.align(Alignment.BottomEnd).navigationBarsPadding().padding(end = 18.dp, bottom = 28.dp))
    }
}

@Composable
private fun countLine(count: Int, status: SyncStatus?, offline: Boolean): String {
    val notes = pluralStringResource(Res.plurals.notes_count, count, count)
    val sync = when {
        status == null -> return notes
        status.running -> stringResource(Res.string.count_syncing)
        status.error != null -> stringResource(Res.string.count_error)
        offline -> stringResource(Res.string.count_offline)
        status.pending > 0 -> stringResource(Res.string.count_pending, status.pending)
        else -> stringResource(Res.string.count_synced)
    }
    return "$notes · $sync"
}

@Composable
private fun EmptyList(searching: Boolean) {
    val c = BrainTheme.colors
    Column(Modifier.fillMaxWidth().padding(horizontal = 20.dp, vertical = 60.dp), horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Icon(Icons.Rounded.StickyNote2, null, tint = c.t3, modifier = Modifier.size(36.dp))
        Text(stringResource(if (searching) Res.string.search_empty else Res.string.list_empty),
            style = BrainType.body.copy(fontWeight = FontWeight.Medium), color = c.t2)
    }
}

/** «New note»: pill 56, filled t1, bottom-right. */
@Composable
private fun NewNoteFab(onClick: () -> Unit, modifier: Modifier = Modifier) {
    val c = BrainTheme.colors
    Row(
        modifier.height(56.dp).shadow(14.dp, CircleShape, ambientColor = Color.Black, spotColor = Color.Black.copy(alpha = 0.5f))
            .clip(CircleShape).background(c.t1).clickable(role = Role.Button, onClick = onClick)
            .padding(start = 18.dp, end = 22.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        Icon(Icons.Rounded.Edit, null, tint = c.bg, modifier = Modifier.size(22.dp))
        Text(stringResource(Res.string.new_note), style = BrainType.body.copy(fontWeight = FontWeight.SemiBold), color = c.bg)
    }
}

/** Note card: radius 20, `line` border; title (+ amber star), 2-line preview, date · folder chip · checklist chip. */
@Composable
private fun NoteCardV2(n: LocalNote, selected: Boolean, showFolder: Boolean, now: Long, dates: NoteDates, justNowSeconds: Long, onClick: () -> Unit, modifier: Modifier = Modifier) {
    val c = BrainTheme.colors
    val scale = LocalNoteScale.current
    val untitled = stringResource(Res.string.untitled)
    val snippet = remember(n.content, n.title) { snippetOf(n) }
    val progress = remember(n.content) { Checklists.progress(n.content) }
    val shape = RoundedCornerShape(Radii.tile)
    Column(
        modifier.fillMaxWidth().clip(shape).background(if (selected) c.s2 else c.s1)
            .border(1.dp, if (selected) c.line2 else c.line, shape)
            .clickable(onClick = onClick).padding(horizontal = 16.dp, vertical = 14.dp),
        verticalArrangement = Arrangement.spacedBy(6.dp),
    ) {
        Row(verticalAlignment = Alignment.Top, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Text(n.title.ifBlank { untitled }, style = BrainType.cardTitle.copy(fontSize = BrainFontSize.s15_5 * scale, lineHeight = 20.sp * scale, letterSpacing = (-0.2).sp),
                color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f))
            if (n.favorite) Icon(Icons.Rounded.Star, stringResource(Res.string.favorites), tint = c.amber, modifier = Modifier.size(17.dp))
        }
        if (snippet.isNotBlank()) {
            Text(snippet, style = BrainType.bodySmall.copy(fontSize = BrainFontSize.s13_5 * scale, lineHeight = 19.6.sp * scale), color = c.t2,
                maxLines = 2, overflow = TextOverflow.Ellipsis)
        }
        Row(Modifier.padding(top = 4.dp), horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
            Text(NotePeriods.cardDate(n.modified, now, dates, stringResource(Res.string.age_now), justNowSeconds), style = BrainType.mono.copy(fontSize = BrainFontSize.s11_5), color = c.t3, maxLines = 1)
            if (showFolder && n.category.isNotEmpty()) MiniChip(n.category.substringAfterLast('/'), Icons.Rounded.Folder, mono = false)
            progress?.let { (d, t) -> MiniChip("$d/$t", Icons.Rounded.CheckBox, mono = true) }
            Spacer(Modifier.weight(1f))
            if (n.conflict) MiniChip(stringResource(Res.string.badge_conflict), Icons.Rounded.CallSplit, mono = false, tint = c.rose)
            else if (n.dirty) {
                val d = stringResource(Res.string.badge_unsynced)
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
        Text(text, style = (if (mono) BrainType.mono else BrainType.label).copy(fontSize = BrainFontSize.s11_5, lineHeight = 12.sp), color = tint,
            maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.widthIn(max = 140.dp))
    }
}
