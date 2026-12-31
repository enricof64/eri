// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.tasks.screens

import io.github.enricof64.eri.ui.theme.Radii
import io.github.enricof64.eri.tasks.ui.TasksUi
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
import androidx.compose.material.icons.outlined.Apps
import androidx.compose.material.icons.outlined.DateRange
import androidx.compose.material.icons.outlined.Inbox
import androidx.compose.material.icons.outlined.TaskAlt
import androidx.compose.material.icons.outlined.ShoppingBasket
import androidx.compose.material.icons.outlined.Today
import androidx.compose.material.icons.rounded.Add
import androidx.compose.material.icons.rounded.Apps
import androidx.compose.material.icons.rounded.DateRange
import androidx.compose.material.icons.rounded.Inbox
import androidx.compose.material.icons.rounded.AssignmentInd
import androidx.compose.material.icons.rounded.ShoppingBasket
import androidx.compose.material.icons.automirrored.rounded.Label
import androidx.compose.material.icons.rounded.Settings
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
import io.github.enricof64.eri.tasks.data.WorkProjectRef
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
enum class SyncDot { OK, OFFLINE, ERROR }

/** Android's drawer, fed with the state of the phone's view model. */
@Composable
fun TasksDrawer(
    ui: TasksUi,
    appName: String,
    shopAvailable: Boolean,
    shopToBuy: Int,
    shopping: Boolean,
    online: Boolean,
    syncLine: String,
    syncDot: SyncDot,
    onPick: (BoardView) -> Unit,
    onShopping: () -> Unit,
    onNewList: () -> Unit,
    onEdit: (LocalList) -> Unit,
    onDelete: (LocalList) -> Unit,
    onSettings: () -> Unit,
    /** SPEC §79: «Work: assigned to me» (read-only), when the person turned it on; null = not shown. */
    workCount: Int? = null,
    work: Boolean = false,
    onWork: () -> Unit = {},
    /** SPEC §778.5: the work projects, each opening the editable project board; empty = no section. */
    projects: List<WorkProjectRef> = emptyList(),
    openProject: String? = null,
    onProject: (WorkProjectRef) -> Unit = {},
    /** «All» (tasks and tickets in one list): shown when [onItems] is given. */
    itemsOpen: Boolean = false,
    onItems: (() -> Unit)? = null,
) = TasksDrawerBody(
    ui.view, ui.lists, ui.hidden, ui.labels, ui.counts, ui.me, appName, online, syncLine, syncDot, onPick, onNewList, onEdit, onDelete, onSettings,
    shopAvailable = shopAvailable, shopToBuy = shopToBuy, shopping = shopping, onShopping = onShopping,
    workCount = workCount, work = work, onWork = onWork,
    projects = projects, openProject = openProject, onProject = onProject, itemsOpen = itemsOpen, onItems = onItems,
)

/**
 * The drawer (296 dp): orb + app name, the main places with their counts (filled icon on the active one), Shopping (Mealie)
 * when there is one, LISTS with a colour dot, the members of a shared one and the open count (long press: edit / delete,
 * and share when [onShare] is given), «+ New list», labels, settings, and the sync line at the bottom. Android and iOS.
 */
@OptIn(ExperimentalFoundationApi::class)
@Composable
fun TasksDrawerBody(
    view: BoardView,
    lists: List<LocalList>,
    hidden: Set<String>,
    labels: List<String>,
    counts: Map<String, Int>,
    me: String?,
    appName: String,
    online: Boolean,
    syncLine: String,
    syncDot: SyncDot,
    onPick: (BoardView) -> Unit,
    onNewList: () -> Unit,
    onEdit: (LocalList) -> Unit,
    onDelete: (LocalList) -> Unit,
    onSettings: () -> Unit,
    onShare: ((LocalList) -> Unit)? = null,
    shopAvailable: Boolean = false,
    shopToBuy: Int = 0,
    shopping: Boolean = false,
    onShopping: () -> Unit = {},
    /** Open work tickets assigned to me (null = the Work entry is not offered), and whether that screen is the open one. */
    workCount: Int? = null,
    work: Boolean = false,
    onWork: () -> Unit = {},
    /** The open count next to each label (iOS shows it; Android never did). */
    labelCounts: Boolean = false,
    /** SPEC §778.5: «Progetti» — work projects that open as an editable board (not read-only like [work]). */
    projects: List<WorkProjectRef> = emptyList(),
    openProject: String? = null,
    onProject: (WorkProjectRef) -> Unit = {},
    /** «All»: tasks and tickets in one list. Offered when [onItems] is given; [itemsOpen] = that screen is the open one. */
    itemsOpen: Boolean = false,
    onItems: (() -> Unit)? = null,
) {
    val c = BrainTheme.colors
    Column(Modifier.fillMaxHeight().widthIn(max = 296.dp).background(c.bg).statusBarsPadding()) {
        Row(Modifier.padding(horizontal = 20.dp, vertical = 14.dp), verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(10.dp)) {
            EriOrb(size = 28.dp, mode = OrbMode.IDLE, style = OrbStyle.TopBar)
            Text(appName, style = BrainType.cardTitle.copy(fontSize = BrainType.cardTitle.fontSize * 1.24f), color = c.t1, modifier = Modifier.weight(1f))
        }
        Column(Modifier.weight(1f).verticalScroll(rememberScrollState()).padding(horizontal = 10.dp)) {
            @Composable
            fun main(v: BoardView, label: String, icon: ImageVector, filled: ImageVector, count: Int?) {
                val active = !shopping && !work && !itemsOpen && view == v
                DrawerItem(label, active, count, leading = {
                    Icon(if (active) filled else icon, null, tint = if (active) c.t1 else c.t2, modifier = Modifier.size(21.dp))
                }, onClick = { onPick(v) })
            }
            if (onItems != null) DrawerItem(stringResource(Res.string.items_drawer), itemsOpen, null, leading = {
                Icon(if (itemsOpen) Icons.Rounded.Apps else Icons.Outlined.Apps, null, tint = if (itemsOpen) c.t1 else c.t2, modifier = Modifier.size(21.dp))
            }, onClick = onItems)
            main(BoardView.Inbox, stringResource(Res.string.view_inbox), Icons.Outlined.Inbox, Icons.Rounded.Inbox, counts["inbox"])
            main(BoardView.Today, stringResource(Res.string.view_today), Icons.Outlined.Today, Icons.Rounded.Today, counts["today"])
            main(BoardView.Upcoming, stringResource(Res.string.view_upcoming), Icons.Outlined.DateRange, Icons.Rounded.DateRange, counts["upcoming"])
            if (shopAvailable) DrawerItem(stringResource(Res.string.shopping), shopping, shopToBuy, leading = {
                Icon(if (shopping) Icons.Rounded.ShoppingBasket else Icons.Outlined.ShoppingBasket, null,
                    tint = if (shopping) c.t1 else c.t2, modifier = Modifier.size(21.dp))
            }, onClick = onShopping)
            main(BoardView.Overdue, stringResource(Res.string.view_overdue), Icons.Rounded.WarningAmber, Icons.Rounded.WarningAmber, counts["overdue"])
            if (lists.any { it.isShared }) main(BoardView.Assigned, stringResource(Res.string.view_assigned), Icons.Rounded.AssignmentInd,
                Icons.Rounded.AssignmentInd, counts["assigned"])
            main(BoardView.Completed, stringResource(Res.string.view_completed), Icons.Outlined.TaskAlt, Icons.Rounded.TaskAlt, counts["completed"])

            GroupOverline(stringResource(Res.string.lists), Modifier.padding(start = 10.dp, top = 14.dp, bottom = 4.dp))
            // SPEC §79: the work tickets next to the personal lists, in the Work tint, read-only
            if (workCount != null) DrawerItem(stringResource(Res.string.work_list_title), work, workCount, leading = {
                Box(Modifier.size(21.dp), contentAlignment = Alignment.Center) { Box(Modifier.size(10.dp).clip(CircleShape).background(c.lilac)) }
            }, onClick = onWork)
            lists.filter { it.id !in hidden }.forEach { l ->
                ListItem(l, active = !shopping && !work && !itemsOpen && view == BoardView.InList(l.id), count = counts["list:" + l.id], me = me,
                    online = online, onClick = { onPick(BoardView.InList(l.id)) }, onEdit = { onEdit(l) }, onDelete = { onDelete(l) },
                    onShare = onShare?.let { share -> { share(l) } })
            }
            DrawerItem(stringResource(Res.string.new_list_drawer), false, null, leading = {
                Icon(Icons.Rounded.Add, null, tint = c.t2, modifier = Modifier.size(21.dp))
            }, onClick = onNewList)
            if (projects.isNotEmpty()) {
                GroupOverline(stringResource(Res.string.projects_title), Modifier.padding(start = 10.dp, top = 14.dp, bottom = 4.dp))
                projects.forEach { p ->
                    DrawerItem(listOfNotNull(p.name, p.space.name.takeIf { it.isNotBlank() }?.let { "· $it" }).joinToString(" "),
                        !shopping && !work && openProject == p.id, null, leading = {
                            Box(Modifier.size(21.dp), contentAlignment = Alignment.Center) { Box(Modifier.size(10.dp).clip(RoundedCornerShape(Radii.track)).background(c.lilac)) }
                        }, onClick = { onProject(p) })
                }
            }
            if (!online) Text(stringResource(Res.string.online_only), style = BrainType.meta, color = c.t3,
                modifier = Modifier.padding(horizontal = 14.dp, vertical = 4.dp))
            if (labels.isNotEmpty()) {
                GroupOverline(stringResource(Res.string.labels), Modifier.padding(start = 10.dp, top = 14.dp, bottom = 4.dp))
                labels.forEach { l ->
                    val v = BoardView.Label(l)
                    DrawerItem("#$l", !shopping && view == v, if (labelCounts) counts["label:" + l.lowercase()] else null, leading = {
                        Icon(Icons.AutoMirrored.Rounded.Label, null, tint = c.t2, modifier = Modifier.size(19.dp))
                    }, onClick = { onPick(v) })
                }
            }
            Spacer(Modifier.height(8.dp))
            DrawerItem(stringResource(Res.string.settings), false, null, leading = {
                Icon(Icons.Rounded.Settings, null, tint = c.t2, modifier = Modifier.size(21.dp))
            }, onClick = onSettings)
            Spacer(Modifier.height(8.dp))
        }
        Row(
            Modifier.fillMaxWidth().background(c.bg).drawTopLine(c.line).padding(start = 20.dp, end = 20.dp, top = 12.dp, bottom = 18.dp),
            verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp),
        ) {
            Box(Modifier.size(6.dp).clip(CircleShape).background(when (syncDot) {
                SyncDot.OK -> c.aqua; SyncDot.OFFLINE -> c.amber; SyncDot.ERROR -> c.rose
            }))
            Text(syncLine, style = BrainType.mono.copy(fontSize = BrainType.mono.fontSize * 0.88f), color = c.t3, maxLines = 2)
        }
    }
}

private fun Modifier.drawTopLine(color: Color): Modifier = drawBehind {
    drawLine(color, Offset(0f, 0f), Offset(size.width, 0f), 1.dp.toPx())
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
    trailing: (@Composable () -> Unit)? = null,
) {
    val c = BrainTheme.colors
    Row(
        Modifier.fillMaxWidth().height(46.dp).clip(RoundedCornerShape(Radii.row)).background(if (active) c.s2 else Color.Transparent)
            .combinedClickable(role = Role.Tab, onClick = onClick, onLongClick = onLongClick)
            .padding(horizontal = 14.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(14.dp),
    ) {
        Box(Modifier.width(21.dp), contentAlignment = Alignment.Center) { leading() }
        Row(Modifier.weight(1f), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            Text(label, style = BrainType.label.copy(fontSize = BrainType.label.fontSize * 1.16f), color = if (active) c.t1 else c.t2,
                maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f, fill = false))
            trailing?.invoke()
        }
        if (count != null && count > 0) Text(count.toString(), style = BrainType.mono, color = if (active) c.t1 else c.t3)
    }
}

/** A list in the drawer: dot, name, members of a shared list, open count; long press = edit / share / delete. */
@Composable
private fun ListItem(
    l: LocalList, active: Boolean, count: Int?, me: String?, online: Boolean,
    onClick: () -> Unit, onEdit: () -> Unit, onDelete: () -> Unit, onShare: (() -> Unit)?,
) {
    var menu by remember { mutableStateOf(false) }
    Box {
        DrawerItem(l.name, active, count, leading = {
            Box(Modifier.size(9.dp).clip(CircleShape).background(listDot(l)))
        }, onClick = onClick, onLongClick = { menu = true }, trailing = if (l.isShared) ({ MemberAvatars(l.members, me, size = 18) }) else null)
        DropdownMenu(expanded = menu, onDismissRequest = { menu = false }) {
            if (!l.shared) DropdownMenuItem(text = { Text(stringResource(Res.string.list_edit)) }, enabled = online,
                onClick = { menu = false; onEdit() })
            if (!l.shared && onShare != null) DropdownMenuItem(text = { Text(stringResource(Res.string.share)) }, enabled = online,
                onClick = { menu = false; onShare() })
            DropdownMenuItem(text = { Text(stringResource(Res.string.delete)) }, enabled = online || l.shared,
                onClick = { menu = false; onDelete() })
        }
    }
}
