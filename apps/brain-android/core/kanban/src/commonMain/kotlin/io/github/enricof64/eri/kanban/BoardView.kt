// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.kanban

import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Add
import androidx.compose.material.icons.rounded.MoreVert
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.kanban.resources.Res
import io.github.enricof64.eri.kanban.resources.kanban_add
import io.github.enricof64.eri.kanban.resources.kanban_add_hint
import io.github.enricof64.eri.kanban.resources.kanban_add_to
import io.github.enricof64.eri.kanban.resources.kanban_archived
import io.github.enricof64.eri.kanban.resources.kanban_blocked_by
import io.github.enricof64.eri.kanban.resources.kanban_children
import io.github.enricof64.eri.kanban.resources.kanban_conflict
import io.github.enricof64.eri.kanban.resources.kanban_empty
import io.github.enricof64.eri.kanban.resources.kanban_executor_assigned
import io.github.enricof64.eri.kanban.resources.kanban_executor_linked
import io.github.enricof64.eri.kanban.resources.kanban_failed
import io.github.enricof64.eri.kanban.resources.kanban_loading
import io.github.enricof64.eri.kanban.resources.kanban_mine
import io.github.enricof64.eri.kanban.resources.kanban_move_to
import io.github.enricof64.eri.kanban.resources.kanban_new
import io.github.enricof64.eri.kanban.resources.kanban_progress
import io.github.enricof64.eri.kanban.resources.kanban_search
import io.github.enricof64.eri.ui.components.BrainChip
import io.github.enricof64.eri.ui.components.BrainSearchField
import io.github.enricof64.eri.ui.components.DataDot
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Radii
import io.github.enricof64.eri.ui.theme.Space as Gap
import kotlinx.coroutines.delay
import org.jetbrains.compose.resources.stringResource

/** Screens at least this wide show every column side by side; narrower ones show one column at a time. */
private val WIDE = 720.dp

/**
 * ERI Board renderer (SPEC §778.2): the columns of [controller], a progress line, «Mie», search, quick add.
 * Wide: all columns side by side. Phone: a strip of column chips and the active column. Every card has the
 * «Sposta in…» menu (the way to move a card on a phone and for accessibility); read-only boards have no menu and
 * no quick add. Polls [controller] every [pollMs] ms while it is composed.
 *
 * Drag between columns is the web client's gesture; here the menu is the way (SPEC §778.2 allows it on a phone).
 * [personName] turns an assignee id into the name to show.
 */
@Composable
fun BoardView(
    controller: BoardController,
    onOpenCard: (BoardCard) -> Unit,
    modifier: Modifier = Modifier,
    onNewCard: (() -> Unit)? = null,
    personName: (String) -> String = { it },
    pollMs: Long = 5000,
    /** Shown instead of the board when the server has none (older server). */
    unavailable: @Composable () -> Unit = {},
) {
    val s by controller.state.collectAsState()
    LaunchedEffect(controller) {
        controller.start()
        while (true) { delay(pollMs); controller.poll() }
    }
    val c = BrainTheme.colors
    Column(modifier.fillMaxSize()) {
        s.notice?.let { n ->
            LaunchedEffect(n) { delay(3500); controller.noticeShown() }
            Text(
                stringResource(if (n == BoardNotice.Conflict) Res.string.kanban_conflict else Res.string.kanban_failed),
                style = BrainType.meta, color = c.t1,
                modifier = Modifier.fillMaxWidth().background(c.s2).padding(horizontal = Gap.margin, vertical = 8.dp),
            )
        }
        when {
            s.unavailable -> unavailable()
            s.loading -> Text(stringResource(Res.string.kanban_loading), style = BrainType.meta, color = c.t3, modifier = Modifier.padding(Gap.margin))
            s.error != null && s.columns.isEmpty() -> Text(s.error.orEmpty(), style = BrainType.bodySmall, color = c.t2, modifier = Modifier.padding(Gap.margin))
            else -> {
                Bar(s, controller, onNewCard)
                BoxWithConstraints(Modifier.fillMaxSize()) {
                    if (maxWidth >= WIDE) WideColumns(s, controller, onOpenCard, personName)
                    else PhoneColumns(s, controller, onOpenCard, personName)
                }
            }
        }
    }
}

@Composable
private fun Bar(s: BoardUiState, controller: BoardController, onNewCard: (() -> Unit)?) {
    val c = BrainTheme.colors
    Column(Modifier.padding(horizontal = Gap.margin, vertical = 6.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
            Box(Modifier.weight(1f).height(6.dp).clip(RoundedCornerShape(Radii.track)).background(c.s2)) {
                Box(Modifier.fillMaxHeight().fillMaxWidth(s.progress.percent / 100f).background(c.t1))
            }
            Text(stringResource(Res.string.kanban_progress, s.progress.done, s.progress.total), style = BrainType.meta, color = c.t3)
        }
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            BrainChip(stringResource(Res.string.kanban_mine), s.mine, { controller.setMine(!s.mine) })
            BrainSearchField(s.query, controller::setQuery, stringResource(Res.string.kanban_search), Modifier.weight(1f), height = 36.dp)
            if (onNewCard != null && s.can.create) BrainChip(stringResource(Res.string.kanban_new), false, onNewCard, icon = Icons.Rounded.Add)
        }
    }
}

@Composable
private fun PhoneColumns(s: BoardUiState, controller: BoardController, onOpen: (BoardCard) -> Unit, personName: (String) -> String) {
    val by = s.grouped()
    val visible = s.columns.filter { !it.archived }
    Column(Modifier.fillMaxSize()) {
        LazyRow(contentPadding = PaddingValues(horizontal = Gap.margin), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            items(visible, key = { it.key }) { col ->
                BrainChip("${col.label} ${by[col.key].orEmpty().size}", col.key == s.active, { controller.pick(col.key) })
            }
        }
        visible.firstOrNull { it.key == s.active }?.let { col ->
            ColumnBody(col, by[col.key].orEmpty(), s, controller, onOpen, personName, Modifier.weight(1f))
        }
        ArchivedStrip(s, by)
    }
}

@Composable
private fun WideColumns(s: BoardUiState, controller: BoardController, onOpen: (BoardCard) -> Unit, personName: (String) -> String) {
    val by = s.grouped()
    Row(
        Modifier.fillMaxSize().horizontalScroll(rememberScrollState()).padding(horizontal = Gap.margin),
        horizontalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        for (col in s.columns.filter { !it.archived }) {
            Column(Modifier.width(280.dp).fillMaxHeight()) {
                Row(Modifier.padding(horizontal = 4.dp, vertical = 6.dp), verticalAlignment = Alignment.CenterVertically) {
                    Text(col.label, style = BrainType.cardTitle, color = BrainTheme.colors.t1, modifier = Modifier.weight(1f), maxLines = 1, overflow = TextOverflow.Ellipsis)
                    Text(by[col.key].orEmpty().size.toString(), style = BrainType.mono, color = BrainTheme.colors.t3)
                }
                ColumnBody(col, by[col.key].orEmpty(), s, controller, onOpen, personName, Modifier.weight(1f))
            }
        }
    }
}

@Composable
private fun ArchivedStrip(s: BoardUiState, by: Map<String, List<BoardCard>>) {
    val n = s.columns.filter { it.archived }.sumOf { by[it.key].orEmpty().size }
    if (n > 0) Text(stringResource(Res.string.kanban_archived, n), style = BrainType.meta, color = BrainTheme.colors.t3, modifier = Modifier.padding(Gap.margin))
}

@Composable
private fun ColumnBody(
    col: BoardColumn, cards: List<BoardCard>, s: BoardUiState, controller: BoardController,
    onOpen: (BoardCard) -> Unit, personName: (String) -> String, modifier: Modifier,
) {
    val c = BrainTheme.colors
    LazyColumn(modifier.fillMaxWidth(), contentPadding = PaddingValues(vertical = 6.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        if (cards.isEmpty()) item { Text(stringResource(Res.string.kanban_empty), style = BrainType.meta, color = c.t3, modifier = Modifier.padding(start = Gap.margin, top = 4.dp)) }
        items(cards, key = { it.id }) { card -> CardItem(card, s, controller, onOpen, personName) }
        if (s.can.create) item(key = "add-${col.key}") { QuickAdd(col, controller) }
    }
}

@Composable
private fun CardItem(card: BoardCard, s: BoardUiState, controller: BoardController, onOpen: (BoardCard) -> Unit, personName: (String) -> String) {
    val c = BrainTheme.colors
    val shape = RoundedCornerShape(Radii.card)
    var menu by remember { mutableStateOf(false) }
    val blockers = card.blockedBy.filter { it.open }.map { it.ref }
    Column(
        Modifier.fillMaxWidth().padding(horizontal = Gap.margin).clip(shape).background(c.s1).border(1.dp, c.line, shape)
            .clickable { onOpen(card) }.padding(horizontal = 14.dp, vertical = 10.dp),
        verticalArrangement = Arrangement.spacedBy(5.dp),
    ) {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Text(card.ref, style = BrainType.mono, color = c.t3)
            when (card.priority) { "urgent", "high" -> DataDot(c.rose, size = 7.dp); "medium" -> DataDot(c.amber, size = 7.dp); else -> Unit }
            card.executor?.let {
                Text(
                    stringResource(if (it.state == "assigned") Res.string.kanban_executor_assigned else Res.string.kanban_executor_linked),
                    style = BrainType.label, color = c.t2, modifier = Modifier.border(1.dp, c.line2, CircleShape).padding(horizontal = 7.dp, vertical = 1.dp),
                )
            }
            Box(Modifier.weight(1f))
            if (s.can.move) Box {
                val desc = stringResource(Res.string.kanban_move_to)
                Icon(Icons.Rounded.MoreVert, desc, tint = c.t2, modifier = Modifier.size(32.dp).clickable { menu = true }.padding(4.dp).semantics { contentDescription = desc })
                DropdownMenu(menu, { menu = false }) {
                    s.columns.forEach { col ->
                        DropdownMenuItem(text = { Text(col.label) }, enabled = col.key != card.column, onClick = { menu = false; controller.move(card.id, col.key) })
                    }
                }
            }
        }
        Text(card.title, style = BrainType.bodySmall, color = c.t1)
        val meta = listOfNotNull(
            card.assignee?.let { personName(it.id) }, card.due?.take(10),
            card.children.takeIf { it.total > 0 }?.let { stringResource(Res.string.kanban_children, it.done, it.total) },
            if (card.links.any { it.kind == "pr" }) "PR" else null,
        )
        if (meta.isNotEmpty()) Text(meta.joinToString(" · "), style = BrainType.meta, color = c.t3)
        if (blockers.isNotEmpty()) Text("⛔ " + stringResource(Res.string.kanban_blocked_by, blockers.joinToString(", ")), style = BrainType.meta, color = c.rose)
    }
}

@Composable
private fun QuickAdd(col: BoardColumn, controller: BoardController) {
    val c = BrainTheme.colors
    var text by remember { mutableStateOf("") }
    val label = stringResource(Res.string.kanban_add_to, col.label)
    Box(Modifier.fillMaxWidth().padding(horizontal = Gap.margin).heightIn(min = 40.dp).semantics { contentDescription = label }, contentAlignment = Alignment.CenterStart) {
        if (text.isEmpty()) Text(stringResource(Res.string.kanban_add), style = BrainType.meta, color = c.t3)
        BasicTextField(
            value = text, onValueChange = { text = it }, singleLine = true,
            textStyle = BrainType.bodySmall.copy(color = c.t1), cursorBrush = SolidColor(c.t1),
            keyboardOptions = KeyboardOptions(imeAction = ImeAction.Done),
            keyboardActions = KeyboardActions(onDone = { controller.create(text, col.key); text = "" }),
            modifier = Modifier.fillMaxWidth(),
        )
    }
}
