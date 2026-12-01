// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.tasks.screens

import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.background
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
import org.jetbrains.compose.resources.stringResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.tasks.resources.Res
import io.github.enricof64.eri.tasks.resources.*
import io.github.enricof64.eri.tasks.data.LocalList
import io.github.enricof64.eri.tasks.data.LocalTask
import io.github.enricof64.eri.tasks.domain.BoardRow
import io.github.enricof64.eri.tasks.domain.BoardView
import io.github.enricof64.eri.tasks.domain.TaskBoard
import io.github.enricof64.eri.tasks.ui.TasksUi
import kotlinx.datetime.TimeZone
import kotlin.time.Clock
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
    val zone = TimeZone.currentSystemDefault()
    val now = Clock.System.now()
    val today = TaskBoard.today(now, zone)
    Column(modifier.fillMaxSize()) {
        TaskTopBar(onMenu) {
            if (!searching) topActions()
            if (searching) {
                IconButton(onClick = { onSearch(false) }) { Icon(Icons.Rounded.Close, stringResource(Res.string.close), tint = c.t1) }
            } else {
                IconButton(onClick = { onSearch(true) }) {
                    Icon(Icons.Rounded.Search, stringResource(Res.string.search), tint = c.t1, modifier = Modifier.size(22.dp))
                }
            }
        }
        LazyColumn(state = listState, contentPadding = PaddingValues(bottom = 150.dp), modifier = Modifier.fillMaxSize()) {
            item(key = "title") {
                if (searching) {
                    BrainSearchField(searchText, onSearchText, stringResource(Res.string.search_hint),
                        modifier = Modifier.padding(start = 16.dp, end = 16.dp, bottom = 14.dp))
                } else ScreenHeading(title, subtitle, progress = progress)
            }
            if (banner != null) item(key = "banner") { Banner(banner) }
            header?.invoke(this)
            if (ui.loaded && rows.none { it is BoardRow.Item }) {
                item(key = "empty") { EmptyState(if (ui.view == BoardView.Today) stringResource(Res.string.empty_today_hint) else null) }
            }
            itemsIndexed(rows, key = { _, r -> rowKey(r) }) { i, r ->
                when (r) {
                    is BoardRow.Header -> HeaderRow(r, today)
                    is BoardRow.Item -> {
                        val first = i == 0 || rows[i - 1] is BoardRow.Header
                        val last = i == rows.lastIndex || rows[i + 1] is BoardRow.Header
                        TaskRowItem(
                            item = r, lists = ui.lists, showList = showList, showDay = showDay, today = today, zone = zone,
                            lateDays = TaskBoard.lateDays(r.task, now, zone), first = first, last = last,
                            onOpen = { actions.onOpen(r.task) }, onToggle = { actions.onToggle(r.task) }, onSnooze = { actions.onSnooze(r.task) },
                            me = ui.me, fresh = r.task.localId in ui.fresh,
                            dragging = drag.key == r.task.localId, dragOffset = drag.offset,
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

/** The «show completed» toggle of a list's top bar. */
@Composable
fun ShowDoneButton(showDone: Boolean, onToggle: () -> Unit) {
    val c = BrainTheme.colors
    IconButton(onClick = onToggle) {
        Icon(if (showDone) Icons.Rounded.VisibilityOff else Icons.Rounded.Visibility,
            stringResource(if (showDone) Res.string.hide_done else Res.string.show_done), tint = c.t1, modifier = Modifier.size(22.dp))
    }
}
