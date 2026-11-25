package io.github.enricof64.eri.tasks.ui

import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.background
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyListScope
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.Label
import androidx.compose.material.icons.rounded.Add
import androidx.compose.material.icons.rounded.AssignmentInd
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.DateRange
import androidx.compose.material.icons.rounded.Inbox
import androidx.compose.material.icons.rounded.Menu
import androidx.compose.material.icons.rounded.Search
import androidx.compose.material.icons.rounded.Settings
import androidx.compose.material.icons.rounded.ShoppingBasket
import androidx.compose.material.icons.rounded.TaskAlt
import androidx.compose.material.icons.rounded.Today
import androidx.compose.material.icons.rounded.Visibility
import androidx.compose.material.icons.rounded.VisibilityOff
import androidx.compose.material.icons.rounded.WarningAmber
import androidx.compose.material.icons.outlined.DateRange
import androidx.compose.material.icons.outlined.Inbox
import androidx.compose.material.icons.outlined.ShoppingBasket
import androidx.compose.material.icons.outlined.TaskAlt
import androidx.compose.material.icons.outlined.Today
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.tasks.R
import io.github.enricof64.eri.tasks.data.LocalList
import io.github.enricof64.eri.tasks.data.LocalTask
import io.github.enricof64.eri.tasks.domain.BoardRow
import io.github.enricof64.eri.tasks.domain.BoardView
import io.github.enricof64.eri.ui.components.BrainSearchField
import io.github.enricof64.eri.ui.components.EriOrb
import io.github.enricof64.eri.ui.components.OrbMode
import io.github.enricof64.eri.ui.components.OrbStyle
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType

/** What a list screen does with its rows (the ViewModel in the app, no-ops in the gallery). */
class TaskListActions(
    val onOpen: (LocalTask) -> Unit,
    val onToggle: (LocalTask) -> Unit,
    val onSnooze: (LocalTask) -> Unit,
    val onDropped: (LocalTask, List<BoardRow>) -> Unit,
)

/** The 56 dp bar of every screen: menu on the left, actions on the right. */
@Composable
fun TaskTopBar(onMenu: () -> Unit, modifier: Modifier = Modifier, actions: @Composable () -> Unit = {}) {
    val c = BrainTheme.colors
    Row(modifier.fillMaxWidth().statusBarsPadding().height(56.dp).padding(horizontal = 8.dp), verticalAlignment = Alignment.CenterVertically) {
        IconButton(onClick = onMenu, modifier = Modifier.size(44.dp)) {
            Icon(Icons.Rounded.Menu, stringResource(R.string.menu), tint = c.t1, modifier = Modifier.size(23.dp))
        }
        Spacer(Modifier.weight(1f))
        actions()
    }
}

/**
 * A list screen of the redesign: top bar (menu, search, «show completed» on
 * a list), title + subtitle (+ the day's progress on «Oggi»), an optional
 * card under the title ([header]: ERI's day plan), then the groups as cards
 * with Mono overlines. Room at the bottom for the sticky quick-add bar.
 */
@Composable
fun TaskListScreen(
    ui: TasksUi,
    title: String,
    subtitle: String?,
    progress: Float?,
    banner: String?,
    searching: Boolean,
    searchText: String,
    onSearchText: (String) -> Unit,
    onSearch: (Boolean) -> Unit,
    onMenu: () -> Unit,
    actions: TaskListActions,
    modifier: Modifier = Modifier,
    topActions: @Composable () -> Unit = {},
    header: (LazyListScope.() -> Unit)? = null,
) {
    val c = BrainTheme.colors
    val listState = rememberLazyListState()
    val drag = remember(listState) { DragState(listState) }
    val all = if (drag.key != null) drag.rows else ui.rows
    // empty days of Prossimi stay drop targets while dragging, hidden otherwise
    val rows = if (drag.key != null) all else all.filterIndexed { i, r -> r !is BoardRow.Header || all.getOrNull(i + 1) is BoardRow.Item }
    val showList = ui.view !is BoardView.InList && ui.view != BoardView.Inbox
    val showDay = ui.view != BoardView.Today && ui.view != BoardView.Upcoming
    Column(modifier.fillMaxSize()) {
        TaskTopBar(onMenu) {
            if (!searching) topActions()
            if (searching) {
                IconButton(onClick = { onSearch(false) }) { Icon(Icons.Rounded.Close, stringResource(R.string.close), tint = c.t1) }
            } else {
                IconButton(onClick = { onSearch(true) }) {
                    Icon(Icons.Rounded.Search, stringResource(R.string.search), tint = c.t1, modifier = Modifier.size(22.dp))
                }
            }
        }
        LazyColumn(state = listState, contentPadding = PaddingValues(bottom = 150.dp), modifier = Modifier.fillMaxSize()) {
            item(key = "title") {
                if (searching) {
                    BrainSearchField(searchText, onSearchText, stringResource(R.string.search_hint),
                        modifier = Modifier.padding(start = 16.dp, end = 16.dp, bottom = 14.dp))
                } else ScreenHeading(title, subtitle, progress = progress)
            }
            if (banner != null) item(key = "banner") { Banner(banner) }
            header?.invoke(this)
            if (ui.loaded && rows.none { it is BoardRow.Item }) {
                item(key = "empty") { EmptyState(if (ui.view == BoardView.Today) stringResource(R.string.empty_today_hint) else null) }
            }
            itemsIndexed(rows, key = { _, r -> rowKey(r) }) { i, r ->
                when (r) {
                    is BoardRow.Header -> HeaderRow(r)
                    is BoardRow.Item -> {
                        val first = i == 0 || rows[i - 1] is BoardRow.Header
                        val last = i == rows.lastIndex || rows[i + 1] is BoardRow.Header
                        TaskRowItem(
                            item = r, lists = ui.lists, showList = showList, me = ui.me, first = first, last = last,
                            fresh = r.task.localId in ui.fresh, showDay = showDay,
                            dragging = drag.key == r.task.localId, dragOffset = drag.offset,
                            onOpen = actions.onOpen, onToggle = actions.onToggle, onSnooze = actions.onSnooze,
                            onDragStart = { drag.start(r.task, ui.rows) },
                            onDrag = { drag.drag(it) },
                            onDragEnd = {
                                val (task, order) = drag.end()
                                if (task != null) actions.onDropped(task, order)
                            },
                        )
                        if (last) Spacer(Modifier.height(10.dp))
                    }
                }
            }
        }
    }
}

/** Offline / not linked: a quiet line under the title. */
@Composable
fun Banner(text: String) {
    val c = BrainTheme.colors
    Row(
        Modifier.padding(start = 16.dp, end = 16.dp, bottom = 14.dp).fillMaxWidth().clip(RoundedCornerShape(16.dp)).background(c.s2)
            .padding(horizontal = 14.dp, vertical = 10.dp),
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        Icon(Icons.Rounded.WarningAmber, null, tint = c.t2, modifier = Modifier.size(18.dp))
        Text(text, style = BrainType.meta, color = c.t2)
    }
}

/** Orb 80 + «Niente qui» + how to add one. */
@Composable
fun EmptyState(hint: String?) {
    val c = BrainTheme.colors
    Column(Modifier.fillMaxWidth().padding(horizontal = 20.dp, vertical = 60.dp), horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.spacedBy(10.dp)) {
        EriOrb(size = 80.dp, mode = OrbMode.IDLE, style = OrbStyle(core = 0.56f, halo = false))
        Text(stringResource(R.string.empty_title), style = BrainType.cardTitle.copy(fontSize = BrainType.cardTitle.fontSize * 1.1f), color = c.t1)
        Text(hint ?: stringResource(R.string.empty_hint), style = BrainType.meta.copy(fontSize = BrainType.meta.fontSize * 1.04f), color = c.t3)
    }
}

/** How the drawer's footer shows the sync. */
enum class SyncDot { OK, OFFLINE, ERROR }

/**
 * The drawer (296 dp): orb + «ERI Task», the main places with their counts
 * (filled icon on the active one), LISTE with a colour dot and the open
 * count (long press: edit / delete), «+ Nuova lista», labels, settings, and
 * the sync line at the bottom.
 */
@OptIn(ExperimentalFoundationApi::class)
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
    /** SPEC §79: «Lavoro: assegnati a me» (read-only), when the person turned it on; null = not shown. */
    workCount: Int? = null,
    work: Boolean = false,
    onWork: () -> Unit = {},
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
                val active = !shopping && !work && ui.view == v
                DrawerItem(label, active, count, leading = {
                    Icon(if (active) filled else icon, null, tint = if (active) c.t1 else c.t2, modifier = Modifier.size(21.dp))
                }, onClick = { onPick(v) })
            }
            main(BoardView.Inbox, stringResource(R.string.view_inbox), Icons.Outlined.Inbox, Icons.Rounded.Inbox, ui.counts["inbox"])
            main(BoardView.Today, stringResource(R.string.view_today), Icons.Outlined.Today, Icons.Rounded.Today, ui.counts["today"])
            main(BoardView.Upcoming, stringResource(R.string.view_upcoming), Icons.Outlined.DateRange, Icons.Rounded.DateRange, ui.counts["upcoming"])
            if (shopAvailable) DrawerItem(stringResource(R.string.shopping), shopping, shopToBuy, leading = {
                Icon(if (shopping) Icons.Rounded.ShoppingBasket else Icons.Outlined.ShoppingBasket, null,
                    tint = if (shopping) c.t1 else c.t2, modifier = Modifier.size(21.dp))
            }, onClick = onShopping)
            main(BoardView.Overdue, stringResource(R.string.view_overdue), Icons.Rounded.WarningAmber, Icons.Rounded.WarningAmber, ui.counts["overdue"])
            if (ui.lists.any { it.isShared }) main(BoardView.Assigned, stringResource(R.string.view_assigned), Icons.Rounded.AssignmentInd,
                Icons.Rounded.AssignmentInd, ui.counts["assigned"])
            main(BoardView.Completed, stringResource(R.string.view_completed), Icons.Outlined.TaskAlt, Icons.Rounded.TaskAlt, ui.counts["completed"])

            GroupOverline(stringResource(R.string.lists), Modifier.padding(start = 10.dp, top = 14.dp, bottom = 4.dp))
            // SPEC §79: the work tickets next to the personal lists, in the Lavoro tint, read-only
            if (workCount != null) DrawerItem(stringResource(R.string.work_list_title), work, workCount, leading = {
                Box(Modifier.size(21.dp), contentAlignment = Alignment.Center) { Box(Modifier.size(10.dp).clip(CircleShape).background(c.lilac)) }
            }, onClick = onWork)
            ui.lists.filter { it.id !in ui.hidden }.forEach { l ->
                ListItem(l, active = !shopping && !work && ui.view == BoardView.InList(l.id), count = ui.counts["list:" + l.id], me = ui.me,
                    online = online, onClick = { onPick(BoardView.InList(l.id)) }, onEdit = { onEdit(l) }, onDelete = { onDelete(l) })
            }
            DrawerItem(stringResource(R.string.new_list_drawer), false, null, leading = {
                Icon(Icons.Rounded.Add, null, tint = c.t2, modifier = Modifier.size(21.dp))
            }, onClick = onNewList)
            if (!online) Text(stringResource(R.string.online_only), style = BrainType.meta, color = c.t3,
                modifier = Modifier.padding(horizontal = 14.dp, vertical = 4.dp))
            if (ui.labels.isNotEmpty()) {
                GroupOverline(stringResource(R.string.labels), Modifier.padding(start = 10.dp, top = 14.dp, bottom = 4.dp))
                ui.labels.forEach { l ->
                    val v = BoardView.Label(l)
                    DrawerItem("#$l", !shopping && ui.view == v, null, leading = {
                        Icon(Icons.AutoMirrored.Rounded.Label, null, tint = c.t2, modifier = Modifier.size(19.dp))
                    }, onClick = { onPick(v) })
                }
            }
            Spacer(Modifier.height(8.dp))
            DrawerItem(stringResource(R.string.settings), false, null, leading = {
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
        Modifier.fillMaxWidth().height(46.dp).clip(RoundedCornerShape(14.dp)).background(if (active) c.s2 else Color.Transparent)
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

/** A list in the drawer: dot, name, members of a shared list, open count; long press = edit / delete. */
@Composable
private fun ListItem(
    l: LocalList, active: Boolean, count: Int?, me: String?, online: Boolean,
    onClick: () -> Unit, onEdit: () -> Unit, onDelete: () -> Unit,
) {
    var menu by remember { mutableStateOf(false) }
    Box {
        DrawerItem(l.name, active, count, leading = {
            Box(Modifier.size(9.dp).clip(CircleShape).background(listDot(l)))
        }, onClick = onClick, onLongClick = { menu = true }, trailing = if (l.isShared) ({ MemberAvatars(l.members, me, size = 18) }) else null)
        DropdownMenu(expanded = menu, onDismissRequest = { menu = false }) {
            if (!l.shared) DropdownMenuItem(text = { Text(stringResource(R.string.list_edit)) }, enabled = online,
                onClick = { menu = false; onEdit() })
            DropdownMenuItem(text = { Text(stringResource(R.string.delete)) }, enabled = online || l.shared,
                onClick = { menu = false; onDelete() })
        }
    }
}

/** The «show completed» toggle of a list's top bar. */
@Composable
fun ShowDoneButton(showDone: Boolean, onToggle: () -> Unit) {
    val c = BrainTheme.colors
    IconButton(onClick = onToggle) {
        Icon(if (showDone) Icons.Rounded.VisibilityOff else Icons.Rounded.Visibility,
            stringResource(if (showDone) R.string.hide_done else R.string.show_done), tint = c.t1, modifier = Modifier.size(22.dp))
    }
}
