package io.github.enricof64.eri.tasks.screens

import io.github.enricof64.eri.tasks.ui.TasksEnv
import io.github.enricof64.eri.tasks.ui.TasksModel
import io.github.enricof64.eri.tasks.ui.TasksState
import io.github.enricof64.eri.tasks.ui.TasksDev
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.detectDragGesturesAfterLongPress
import androidx.compose.foundation.lazy.LazyListState
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.CheckCircle
import androidx.compose.material.icons.rounded.CloudOff
import androidx.compose.material.icons.rounded.Snooze
import androidx.compose.material.icons.rounded.Repeat
import androidx.compose.material.icons.rounded.Schedule
import androidx.compose.material.icons.rounded.SubdirectoryArrowRight
import androidx.compose.material3.Icon
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.SwipeToDismissBox
import androidx.compose.material3.SwipeToDismissBoxValue
import androidx.compose.material3.Text
import androidx.compose.material3.rememberSwipeToDismissBoxState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.Stable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.zIndex
import androidx.compose.ui.text.style.TextDecoration
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.tasks.data.LocalList
import io.github.enricof64.eri.tasks.data.LocalTask
import io.github.enricof64.eri.tasks.domain.RecurrenceRules
import io.github.enricof64.eri.tasks.domain.BoardRow
import io.github.enricof64.eri.tasks.domain.DueValue
import io.github.enricof64.eri.tasks.domain.Dues
import io.github.enricof64.eri.tasks.resources.Res
import io.github.enricof64.eri.tasks.resources.*
import io.github.enricof64.eri.ui.components.DataDot
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import kotlinx.datetime.LocalDate
import kotlinx.datetime.TimeZone
import org.jetbrains.compose.resources.stringResource

/** Long-press drag of one row (Android); the list on screen while dragging is [rows]. */
@Stable
class DragState(val list: LazyListState) {
    var key by mutableStateOf<String?>(null)
    var offset by mutableFloatStateOf(0f)
    var rows by mutableStateOf<List<BoardRow>>(emptyList())

    fun start(task: LocalTask, current: List<BoardRow>) {
        key = task.localId
        offset = 0f
        rows = current
    }

    /** Moves the dragged row past its neighbours as it crosses their middle. */
    fun drag(dy: Float) {
        val k = key ?: return
        offset += dy
        val info = list.layoutInfo.visibleItemsInfo
        val me = info.firstOrNull { it.key == k } ?: return
        val center = me.offset + offset + me.size / 2f
        val target = info.firstOrNull { it.key != k && center.toInt() in it.offset..(it.offset + it.size) } ?: return
        val from = rows.indexOfFirst { rowKey(it) == k }
        val to = rows.indexOfFirst { rowKey(it) == target.key }
        if (from < 0 || to < 0) return
        val moving = rows[from]
        rows = rows.toMutableList().apply { removeAt(from); add(to, moving) }
        offset += me.offset - target.offset
    }

    fun end(): Pair<LocalTask?, List<BoardRow>> {
        val task = (rows.firstOrNull { rowKey(it) == key } as? BoardRow.Item)?.task
        val out = task to rows
        key = null
        offset = 0f
        return out
    }
}

fun rowKey(r: BoardRow): String = when (r) {
    is BoardRow.Header -> "h:${r.kind}:${r.day}"
    is BoardRow.Item -> r.task.localId
}

/** The overline above a group of cards: «LATE» (rose), «TODAY», «TOMORROW», «THURSDAY 16», «LATER». */
@Composable
fun HeaderRow(h: BoardRow.Header, today: LocalDate) {
    val c = BrainTheme.colors
    GroupOverline(
        headerTitle(h, today), Modifier.fillMaxWidth().padding(start = 16.dp, end = 16.dp, top = 10.dp),
        color = if (h.kind == BoardRow.Kind.OVERDUE) c.rose else c.t3,
    )
}

/**
 * One task in its group card: round check (rose ring = high priority), the title, and a mono meta line: list dot + name,
 * the due (time, or the day too in lists/Inbox/search), «yesterday» / «N d ago» in rose, the sub-step count «1/3», «new»
 * in aqua, the assignee of a shared list, the first two labels, the repeat icon, «not synced»; under it who added or
 * completed a task of a shared list. Swipe right = done, swipe left = tomorrow; with [onDragStart] a long press and a drag
 * reorders the list (Android; [dragging] / [dragOffset] say which row follows the finger).
 */
@OptIn(ExperimentalLayoutApi::class, ExperimentalMaterial3Api::class)
@Composable
fun TaskRowItem(
    item: BoardRow.Item,
    lists: List<LocalList>,
    showList: Boolean,
    showDay: Boolean,
    today: LocalDate,
    zone: TimeZone,
    lateDays: Int,
    first: Boolean,
    last: Boolean,
    onOpen: () -> Unit,
    onToggle: () -> Unit,
    onSnooze: () -> Unit,
    modifier: Modifier = Modifier,
    me: String? = null,
    fresh: Boolean = false,
    dragging: Boolean = false,
    dragOffset: Float = 0f,
    onDragStart: (() -> Unit)? = null,
    onDrag: (Float) -> Unit = {},
    onDragEnd: () -> Unit = {},
) {
    val t = item.task
    val f = t.fields
    val c = BrainTheme.colors
    val segment = Modifier.padding(horizontal = 16.dp)
    // swipe right = done / not done, swipe left = tomorrow; the row stays (the change shows from the store) and the list
    // screen offers Undo
    val swipe = rememberSwipeToDismissBoxState(confirmValueChange = { v ->
        when (v) {
            SwipeToDismissBoxValue.StartToEnd -> onToggle()
            SwipeToDismissBoxValue.EndToStart -> onSnooze()
            else -> Unit
        }
        false
    })
    SwipeToDismissBox(
        state = swipe, modifier = modifier.graphicsTranslation(if (dragging) dragOffset else 0f),
        backgroundContent = {
            val toDone = swipe.dismissDirection == SwipeToDismissBoxValue.StartToEnd
            Row(
                segment.fillMaxSize().cardSegment(first, last, c.s2, c.line).padding(horizontal = Space.xl),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = if (toDone) Arrangement.Start else Arrangement.End,
            ) {
                Icon(if (toDone) Icons.Rounded.CheckCircle else Icons.Rounded.Snooze, null, tint = c.t1, modifier = Modifier.size(18.dp))
                Text(" " + stringResource(if (toDone) (if (f.done) Res.string.action_undone else Res.string.action_done) else Res.string.action_snooze),
                    style = BrainType.label, color = c.t1)
            }
        },
    ) {
        Row(
            segment.fillMaxWidth()
                .cardSegment(first, last, if (dragging) c.s2 else c.s1, c.line)
                .clickable(onClick = onOpen)
                .then(if (onDragStart == null) Modifier else Modifier.pointerInput(t.localId) {
                    detectDragGesturesAfterLongPress(
                        onDragStart = { onDragStart() },
                        onDrag = { change, amount -> change.consume(); onDrag(amount.y) },
                        onDragEnd = { onDragEnd() },
                        onDragCancel = { onDragEnd() },
                    )
                })
                .padding(start = 14.dp + (item.depth * 22).dp, end = 14.dp, top = 12.dp, bottom = 12.dp),
            verticalAlignment = Alignment.Top,
            horizontalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            RoundCheck(f.done, onClick = onToggle, modifier = Modifier.padding(top = 1.dp), urgent = f.priority >= 3 && !f.done,
                description = stringResource(if (f.done) Res.string.action_undone else Res.string.action_done))
            Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(5.dp)) {
                Text(
                    f.title, maxLines = 3, overflow = TextOverflow.Ellipsis,
                    style = BrainType.body.copy(lineHeight = BrainType.body.fontSize * 1.35f),
                    textDecoration = if (f.done) TextDecoration.LineThrough else null,
                    color = if (f.done) c.t3 else c.t1,
                )
                TaskMeta(item, lists, showList, me, fresh, showDay, today, zone, lateDays)
                val list = lists.firstOrNull { it.id == t.listId }
                attributionLine(t, list, me)?.let {
                    Text(it, style = BrainType.meta, color = c.t3, maxLines = 1, overflow = TextOverflow.Ellipsis)
                }
            }
        }
    }
}

/** The mono line under a task's title. */
@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun TaskMeta(
    item: BoardRow.Item, lists: List<LocalList>, showList: Boolean, me: String?, fresh: Boolean, showDay: Boolean,
    today: LocalDate, zone: TimeZone, lateDays: Int,
) {
    val t = item.task
    val c = BrainTheme.colors
    val style = BrainType.mono.copy(fontSize = BrainType.mono.fontSize * 0.96f)
    val list = lists.firstOrNull { it.id == t.listId }
    val due: DueValue? = Dues.parse(t.fields.due, zone)
    val late = if (t.fields.done) 0 else lateDays
    val items = buildList<@Composable () -> Unit> {
        if (showList && list != null) add {
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(5.dp)) {
                DataDot(listDot(list)); Text(list.name, style = style, color = c.t3, maxLines = 1)
            }
        }
        if (due != null && ((showDay && due.date != today) || due.time != null)) add {
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(3.dp)) {
                Icon(Icons.Rounded.Schedule, null, tint = c.t2, modifier = Modifier.size(14.dp))
                val text = when {
                    showDay && due.date != today && late == 0 -> dueText(due, today)
                    due.time != null -> hhmm(due.time!!.hour, due.time!!.minute)
                    else -> dueText(due, today)
                }
                Text(text, style = style, color = c.t2, maxLines = 1)
            }
        }
        if (late > 0) add {
            Text(if (late == 1) stringResource(Res.string.late_yesterday) else stringResource(Res.string.late_days, late),
                style = style, color = c.rose, maxLines = 1)
        }
        if (item.childCount > 0) add {
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(3.dp)) {
                Icon(Icons.Rounded.SubdirectoryArrowRight, null, tint = c.t3, modifier = Modifier.size(14.dp))
                Text(stringResource(Res.string.subtasks_count, item.childDone, item.childCount), style = style, color = c.t3)
            }
        }
        if (fresh) add { Text(stringResource(Res.string.row_new), style = style, color = c.aqua) }
        if (list?.isShared == true) assigneeLabel(t, list, me)?.let { a -> add { Text(a, style = style, color = c.t2, maxLines = 1) } }
        t.fields.labels.take(2).forEach { l -> add { Text("#$l", style = style, color = c.t3, maxLines = 1) } }
        if (t.fields.rrule != null) add {
            Icon(Icons.Rounded.Repeat, RecurrenceRules.describe(t.fields.rrule, isItalian()), tint = c.t3, modifier = Modifier.size(14.dp))
        }
        if (t.dirty) add {
            Icon(Icons.Rounded.CloudOff, stringResource(Res.string.unsynced), tint = c.t3, modifier = Modifier.size(13.dp))
        }
    }
    if (items.isEmpty()) return
    FlowRow(horizontalArrangement = Arrangement.spacedBy(10.dp), verticalArrangement = Arrangement.spacedBy(4.dp),
        itemVerticalAlignment = Alignment.CenterVertically) {
        items.forEach { it() }
    }
}

private fun Modifier.graphicsTranslation(y: Float): Modifier =
    if (y == 0f) this else this.zIndex(1f).graphicsLayer { translationY = y }
