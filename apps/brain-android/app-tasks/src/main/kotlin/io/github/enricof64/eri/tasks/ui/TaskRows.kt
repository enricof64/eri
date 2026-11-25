package io.github.enricof64.eri.tasks.ui

import io.github.enricof64.eri.tasks.screens.attributionLine
import io.github.enricof64.eri.tasks.screens.assigneeLabel
import io.github.enricof64.eri.tasks.screens.cardSegment
import io.github.enricof64.eri.tasks.screens.RoundCheck
import io.github.enricof64.eri.tasks.screens.GroupOverline
import io.github.enricof64.eri.tasks.screens.listDot
import kotlinx.datetime.toJavaLocalDate
import kotlinx.datetime.toKotlinTimeZone
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.detectDragGesturesAfterLongPress
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyListState
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.CheckCircle
import androidx.compose.material.icons.rounded.CloudOff
import androidx.compose.material.icons.rounded.SubdirectoryArrowRight
import androidx.compose.material.icons.rounded.Repeat
import androidx.compose.material.icons.rounded.Schedule
import androidx.compose.material.icons.rounded.Snooze
import androidx.compose.material3.Icon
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
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.zIndex
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.style.TextDecoration
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.tasks.R
import io.github.enricof64.eri.tasks.data.LocalList
import io.github.enricof64.eri.tasks.data.LocalTask
import io.github.enricof64.eri.tasks.domain.Due
import io.github.enricof64.eri.tasks.domain.RecurrenceRules
import io.github.enricof64.eri.tasks.domain.BoardRow
import io.github.enricof64.eri.tasks.domain.TaskBoard
import io.github.enricof64.eri.ui.components.DataDot
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import java.time.LocalDate
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.time.format.TextStyle
import java.util.Locale

/** Long-press drag of one row; the list on screen while dragging is [rows]. */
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

/** Overline of a group: «IN RITARDO» (rose), «OGGI», «DOMANI», «GIOVEDÌ 16», «PIÙ AVANTI». */
@Composable
fun HeaderRow(h: BoardRow.Header) {
    val today = LocalDate.now()
    val overdue = h.kind == BoardRow.Kind.OVERDUE
    val day = h.day?.toJavaLocalDate()
    val title = when {
        overdue -> stringResource(R.string.header_overdue)
        h.kind == BoardRow.Kind.LATER -> stringResource(R.string.header_later)
        day == today -> stringResource(R.string.header_today)
        day == today.plusDays(1) -> stringResource(R.string.header_tomorrow)
        day != null -> day.dayOfWeek.getDisplayName(TextStyle.FULL, (LocalConfiguration.current.locales[0] ?: Locale.ROOT)) + " " + day.dayOfMonth +
            (if (day.year != today.year || day.monthValue != today.monthValue)
                " " + day.month.getDisplayName(TextStyle.SHORT, (LocalConfiguration.current.locales[0] ?: Locale.ROOT)) else "")
        else -> ""
    }
    GroupOverline(title, Modifier.fillMaxWidth().padding(start = 16.dp, end = 16.dp, top = 10.dp),
        color = if (overdue) BrainTheme.colors.rose else BrainTheme.colors.t3)
}

/** «Ven 16 ott 18:00», «Oggi 18:00», «Domani». */
@Composable
fun dueLabel(d: Due): String {
    val today = LocalDate.now()
    val day = when (d.date) {
        today -> stringResource(R.string.header_today)
        today.plusDays(1) -> stringResource(R.string.header_tomorrow)
        else -> d.date.format(DateTimeFormatter.ofPattern(if (d.date.year == today.year) "EEE d MMM" else "d MMM yyyy", (LocalConfiguration.current.locales[0] ?: Locale.ROOT)))
    }
    return if (d is Due.At) "$day ${d.at.toLocalTime().format(DateTimeFormatter.ofPattern("HH:mm"))}" else day
}

/**
 * One task in its group card (redesign v1): round checkbox (rose border =
 * high priority), title 15, a Mono meta line (list dot + name, time, «ieri» /
 * «N gg fa» in rose, sub-steps «1/3», «nuova» in aqua, assignee, labels,
 * repeat, not synced). Swipe right = done, swipe left = tomorrow, long press
 * and drag = reorder (or another day in Prossimi).
 */
@Composable
fun TaskRowItem(
    item: BoardRow.Item,
    lists: List<LocalList>,
    showList: Boolean,
    me: String? = null,
    first: Boolean = true,
    last: Boolean = true,
    fresh: Boolean = false,
    /** Show the day too (lists, Inbox, Search…), not only the time. */
    showDay: Boolean = true,
    dragging: Boolean,
    dragOffset: Float,
    onOpen: (LocalTask) -> Unit,
    onToggle: (LocalTask) -> Unit,
    onSnooze: (LocalTask) -> Unit,
    onDragStart: () -> Unit,
    onDrag: (Float) -> Unit,
    onDragEnd: () -> Unit,
) {
    val t = item.task
    val c = BrainTheme.colors
    val state = rememberSwipeToDismissBoxState(confirmValueChange = { v ->
        when (v) {
            SwipeToDismissBoxValue.StartToEnd -> onToggle(t)
            SwipeToDismissBoxValue.EndToStart -> onSnooze(t)
            else -> Unit
        }
        false                                     // the row stays: the change shows from the store
    })
    val zone = ZoneId.systemDefault()
    val segment = Modifier.padding(horizontal = 16.dp)
    SwipeToDismissBox(
        state = state,
        modifier = Modifier.graphicsTranslation(if (dragging) dragOffset else 0f),
        backgroundContent = {
            val toDone = state.dismissDirection == SwipeToDismissBoxValue.StartToEnd
            Row(
                segment.fillMaxSize().cardSegment(first, last, c.s2, c.line).padding(horizontal = Space.xl),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = if (toDone) Arrangement.Start else Arrangement.End,
            ) {
                Icon(if (toDone) Icons.Rounded.CheckCircle else Icons.Rounded.Snooze, null, tint = c.t1, modifier = Modifier.size(18.dp))
                Text(" " + stringResource(if (toDone) (if (t.fields.done) R.string.action_undone else R.string.action_done) else R.string.action_snooze),
                    style = BrainType.label, color = c.t1)
            }
        },
    ) {
        Row(
            segment.fillMaxWidth()
                .cardSegment(first, last, if (dragging) c.s2 else c.s1, c.line)
                .clickable { onOpen(t) }
                .pointerInput(t.localId) {
                    detectDragGesturesAfterLongPress(
                        onDragStart = { onDragStart() },
                        onDrag = { change, amount -> change.consume(); onDrag(amount.y) },
                        onDragEnd = { onDragEnd() },
                        onDragCancel = { onDragEnd() },
                    )
                }
                .padding(start = 14.dp + (item.depth * 22).dp, end = 14.dp, top = 12.dp, bottom = 12.dp),
            verticalAlignment = Alignment.Top,
            horizontalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            RoundCheck(t.fields.done, onClick = { onToggle(t) }, modifier = Modifier.padding(top = 1.dp),
                urgent = t.fields.priority >= 3 && !t.fields.done,
                description = stringResource(if (t.fields.done) R.string.action_undone else R.string.action_done))
            Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(5.dp)) {
                Text(
                    t.fields.title, maxLines = 3, overflow = TextOverflow.Ellipsis,
                    style = BrainType.body.copy(lineHeight = BrainType.body.fontSize * 1.35f),
                    textDecoration = if (t.fields.done) TextDecoration.LineThrough else null,
                    color = if (t.fields.done) c.t3 else c.t1,
                )
                TaskMeta(item, lists, showList, me, fresh, showDay, zone)
                val list = lists.firstOrNull { it.id == t.listId }
                attributionLine(t, list, me)?.let {
                    Text(it, style = BrainType.meta, color = c.t3, maxLines = 1, overflow = TextOverflow.Ellipsis)
                }
            }
        }
    }
}

/** The Mono line under a task's title. */
@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun TaskMeta(item: BoardRow.Item, lists: List<LocalList>, showList: Boolean, me: String?, fresh: Boolean, showDay: Boolean, zone: ZoneId) {
    val t = item.task
    val c = BrainTheme.colors
    val style = BrainType.mono.copy(fontSize = BrainType.mono.fontSize * 0.96f)
    val list = lists.firstOrNull { it.id == t.listId }
    val due = Due.parse(t.fields.due, zone)
    val now = java.time.ZonedDateTime.now(zone)
    val late = if (t.fields.done) 0 else TaskBoard.lateDays(t, kotlin.time.Instant.fromEpochMilliseconds(now.toInstant().toEpochMilli()), zone.toKotlinTimeZone())
    val today = now.toLocalDate()
    val items = buildList<@Composable () -> Unit> {
        if (showList && list != null) add {
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(5.dp)) {
                DataDot(listDot(list)); Text(list.name, style = style, color = c.t3, maxLines = 1)
            }
        }
        if (due != null && (showDay && due.date != today || due is Due.At)) add {
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(3.dp)) {
                Icon(Icons.Rounded.Schedule, null, tint = c.t2, modifier = Modifier.size(14.dp))
                val text = when {
                    showDay && due.date != today && late == 0 -> dueLabel(due)
                    due is Due.At -> due.at.toLocalTime().format(DateTimeFormatter.ofPattern("HH:mm"))
                    else -> dueLabel(due)
                }
                Text(text, style = style, color = c.t2, maxLines = 1)
            }
        }
        if (late > 0) add {
            Text(if (late == 1) stringResource(R.string.late_yesterday) else stringResource(R.string.late_days, late),
                style = style, color = c.rose, maxLines = 1)
        }
        if (item.childCount > 0) add {
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(3.dp)) {
                Icon(Icons.Rounded.SubdirectoryArrowRight, null, tint = c.t3, modifier = Modifier.size(14.dp))
                Text(stringResource(R.string.subtasks_count, item.childDone, item.childCount), style = style, color = c.t3)
            }
        }
        if (fresh) add { Text(stringResource(R.string.row_new), style = style, color = c.aqua) }
        if (list?.isShared == true) assigneeLabel(t, list, me)?.let { a -> add { Text(a, style = style, color = c.t2, maxLines = 1) } }
        t.fields.labels.take(2).forEach { l -> add { Text("#$l", style = style, color = c.t3, maxLines = 1) } }
        if (t.fields.rrule != null) add {
            Icon(Icons.Rounded.Repeat, RecurrenceRules.describe(t.fields.rrule, Locale.getDefault().language == "it"),
                tint = c.t3, modifier = Modifier.size(14.dp))
        }
        if (t.dirty) add {
            Icon(Icons.Rounded.CloudOff, stringResource(R.string.unsynced), tint = c.t3, modifier = Modifier.size(13.dp))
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
