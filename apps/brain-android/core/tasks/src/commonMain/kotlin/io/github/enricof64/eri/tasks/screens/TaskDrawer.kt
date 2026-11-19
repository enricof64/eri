package io.github.enricof64.eri.tasks.screens

import io.github.enricof64.eri.tasks.ui.TasksEnv
import io.github.enricof64.eri.tasks.ui.TasksModel
import io.github.enricof64.eri.tasks.ui.TasksState
import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.background
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.DateRange
import androidx.compose.material.icons.outlined.Inbox
import androidx.compose.material.icons.outlined.TaskAlt
import androidx.compose.material.icons.outlined.Person
import androidx.compose.material.icons.outlined.Today
import androidx.compose.material.icons.rounded.Add
import androidx.compose.material.icons.rounded.DateRange
import androidx.compose.material.icons.rounded.Inbox
import androidx.compose.material.icons.rounded.Person
import androidx.compose.material.icons.rounded.Settings
import androidx.compose.material.icons.rounded.Tag
import androidx.compose.material.icons.rounded.Work
import androidx.compose.material.icons.rounded.TaskAlt
import androidx.compose.material.icons.rounded.Today
import androidx.compose.material.icons.rounded.WarningAmber
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.tasks.data.LocalList
import io.github.enricof64.eri.tasks.domain.BoardView
import io.github.enricof64.eri.tasks.resources.Res
import io.github.enricof64.eri.tasks.resources.*
import io.github.enricof64.eri.ui.components.EriOrb
import io.github.enricof64.eri.ui.components.OrbMode
import io.github.enricof64.eri.ui.components.OrbStyle
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import org.jetbrains.compose.resources.stringResource

/** How the drawer's footer shows the sync. */
internal enum class SyncDot { OK, OFFLINE, ERROR }

/**
 * The drawer (296 dp, as Android's `TasksDrawer`): orb + app name, the main places with their counts (filled icon on the
 * active one), LISTS with a colour dot and the open count (long press: edit / delete), «+ New list», settings, and the sync
 * line at the bottom. (Shopping, work tickets and labels are Android-only for now; «Share» of a list of mine is in the long-press menu.)
 */
@Composable
internal fun TasksDrawer(
    st: TasksState,
    appName: String,
    online: Boolean,
    syncLine: String,
    syncDot: SyncDot,
    onPick: (BoardView) -> Unit,
    onNewList: () -> Unit,
    onEdit: (LocalList) -> Unit,
    onDelete: (LocalList) -> Unit,
    onShare: (LocalList) -> Unit,
    onSettings: () -> Unit,
    /** Open work tickets assigned to me (null = the Work entry is not offered), and whether that screen is the open one. */
    workCount: Int? = null,
    workOpen: Boolean = false,
    onWork: () -> Unit = {},
) {
    val c = BrainTheme.colors
    Column(Modifier.fillMaxHeight().widthIn(max = 296.dp).background(c.bg).statusBarsPadding()) {
        Row(Modifier.padding(horizontal = 20.dp, vertical = 14.dp), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
            EriOrb(size = 28.dp, mode = OrbMode.IDLE, style = OrbStyle.TopBar)
            Text(appName, style = BrainType.cardTitle.copy(fontSize = BrainType.cardTitle.fontSize * 1.24f), color = c.t1, modifier = Modifier.weight(1f))
        }
        Column(Modifier.weight(1f).verticalScroll(rememberScrollState()).padding(horizontal = 10.dp)) {
            @Composable
            fun main(v: BoardView, label: String, icon: ImageVector, filled: ImageVector, count: Int?) {
                val active = st.view == v && !workOpen
                DrawerItem(label, active, count, leading = { Icon(if (active) filled else icon, null, tint = if (active) c.t1 else c.t2, modifier = Modifier.size(21.dp)) }, onClick = { onPick(v) })
            }
            main(BoardView.Inbox, stringResource(Res.string.view_inbox), Icons.Outlined.Inbox, Icons.Rounded.Inbox, st.counts["inbox"])
            main(BoardView.Today, stringResource(Res.string.view_today), Icons.Outlined.Today, Icons.Rounded.Today, st.counts["today"])
            main(BoardView.Upcoming, stringResource(Res.string.view_upcoming), Icons.Outlined.DateRange, Icons.Rounded.DateRange, st.counts["upcoming"])
            main(BoardView.Overdue, stringResource(Res.string.view_overdue), Icons.Rounded.WarningAmber, Icons.Rounded.WarningAmber, st.counts["overdue"])
            if (st.anyShared) main(BoardView.Assigned, stringResource(Res.string.view_assigned), Icons.Outlined.Person, Icons.Rounded.Person, st.counts["assigned"])
            main(BoardView.Completed, stringResource(Res.string.view_completed), Icons.Outlined.TaskAlt, Icons.Rounded.TaskAlt, st.counts["completed"])

            GroupOverline(stringResource(Res.string.lists), Modifier.padding(start = 10.dp, top = 14.dp, bottom = 4.dp))
            st.lists.forEach { l ->
                ListItem(l, active = st.view == BoardView.InList(l.id) && !workOpen, count = st.counts["list:" + l.id], online = online,
                    onClick = { onPick(BoardView.InList(l.id)) }, onEdit = { onEdit(l) }, onDelete = { onDelete(l) }, onShare = { onShare(l) })
            }
            if (workCount != null) DrawerItem(stringResource(Res.string.work_list_drawer), workOpen, workCount, leading = { Icon(Icons.Rounded.Work, null, tint = if (workOpen) c.t1 else c.t2, modifier = Modifier.size(21.dp)) }, onClick = onWork)
            DrawerItem(stringResource(Res.string.new_list_drawer), false, null, leading = { Icon(Icons.Rounded.Add, null, tint = c.t2, modifier = Modifier.size(21.dp)) }, onClick = onNewList)
            if (st.labels.isNotEmpty()) {
                GroupOverline(stringResource(Res.string.labels), Modifier.padding(start = 10.dp, top = 14.dp, bottom = 4.dp))
                st.labels.forEach { l ->
                    val v = BoardView.Label(l)
                    val active = st.view.let { it is BoardView.Label && it.name.equals(l, true) } && !workOpen
                    DrawerItem("#$l", active, st.counts["label:" + l.lowercase()], leading = { Icon(Icons.Rounded.Tag, null, tint = if (active) c.t1 else c.t2, modifier = Modifier.size(21.dp)) }, onClick = { onPick(v) })
                }
            }
            if (!online) Text(stringResource(Res.string.online_only), style = BrainType.meta, color = c.t3, modifier = Modifier.padding(horizontal = 14.dp, vertical = 4.dp))
            Spacer(Modifier.height(8.dp))
            DrawerItem(stringResource(Res.string.settings), false, null, leading = { Icon(Icons.Rounded.Settings, null, tint = c.t2, modifier = Modifier.size(21.dp)) }, onClick = onSettings)
            Spacer(Modifier.height(8.dp))
        }
        Row(
            Modifier.fillMaxWidth().background(c.bg).drawBehind { drawLine(c.line, Offset(0f, 0f), Offset(size.width, 0f), 1.dp.toPx()) }
                .padding(start = 20.dp, end = 20.dp, top = 12.dp, bottom = 18.dp),
            verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp),
        ) {
            Box(Modifier.size(6.dp).clip(CircleShape).background(when (syncDot) { SyncDot.OK -> c.aqua; SyncDot.OFFLINE -> c.amber; SyncDot.ERROR -> c.rose }))
            Text(syncLine, style = BrainType.mono.copy(fontSize = BrainType.mono.fontSize * 0.88f), color = c.t3, maxLines = 2)
        }
    }
}

/** A row of the drawer: 46 high, radius 14, s2 when active. */
@OptIn(ExperimentalFoundationApi::class)
@Composable
private fun DrawerItem(
    label: String,
    active: Boolean,
    count: Int?,
    leading: @Composable () -> Unit,
    onClick: () -> Unit,
    onLongClick: (() -> Unit)? = null,
) {
    val c = BrainTheme.colors
    Row(
        Modifier.fillMaxWidth().height(46.dp).clip(RoundedCornerShape(14.dp)).background(if (active) c.s2 else Color.Transparent)
            .combinedClickable(role = Role.Tab, onClick = onClick, onLongClick = onLongClick).padding(horizontal = 14.dp),
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(14.dp),
    ) {
        Box(Modifier.width(21.dp), contentAlignment = Alignment.Center) { leading() }
        Text(label, style = BrainType.label.copy(fontSize = BrainType.label.fontSize * 1.16f), color = if (active) c.t1 else c.t2,
            maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f))
        if (count != null && count > 0) Text(count.toString(), style = BrainType.mono, color = if (active) c.t1 else c.t3)
    }
}

/** A list in the drawer: dot, name, open count; long press = edit / delete. */
@Composable
private fun ListItem(l: LocalList, active: Boolean, count: Int?, online: Boolean, onClick: () -> Unit, onEdit: () -> Unit, onDelete: () -> Unit, onShare: () -> Unit) {
    var menu by remember { mutableStateOf(false) }
    Box {
        DrawerItem(l.name, active, count, leading = { Box(Modifier.size(9.dp).clip(CircleShape).background(listDot(l))) }, onClick = onClick, onLongClick = { menu = true })
        DropdownMenu(expanded = menu, onDismissRequest = { menu = false }) {
            if (!l.shared) DropdownMenuItem(text = { Text(stringResource(Res.string.list_edit)) }, enabled = online, onClick = { menu = false; onEdit() })
            if (!l.shared) DropdownMenuItem(text = { Text(stringResource(Res.string.share)) }, enabled = online, onClick = { menu = false; onShare() })
            DropdownMenuItem(text = { Text(stringResource(Res.string.delete)) }, enabled = online || l.shared, onClick = { menu = false; onDelete() })
        }
    }
}
