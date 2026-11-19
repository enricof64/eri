package io.github.enricof64.eri.tasks.screens

import io.github.enricof64.eri.tasks.ui.TasksEnv
import io.github.enricof64.eri.tasks.ui.TasksModel
import io.github.enricof64.eri.tasks.ui.TasksState
import io.github.enricof64.eri.tasks.ui.TasksDev
import androidx.compose.foundation.clickable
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
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.style.TextDecoration
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.tasks.data.LocalList
import io.github.enricof64.eri.tasks.domain.BoardRow
import io.github.enricof64.eri.tasks.domain.DueValue
import io.github.enricof64.eri.tasks.domain.Dues
import io.github.enricof64.eri.tasks.resources.Res
import io.github.enricof64.eri.tasks.resources.*
import io.github.enricof64.eri.ui.components.DataDot
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import kotlinx.datetime.LocalDate
import kotlinx.datetime.TimeZone
import org.jetbrains.compose.resources.stringResource

/** The overline above a group of cards. */
@Composable
internal fun HeaderRow(h: BoardRow.Header, today: LocalDate) {
    val c = BrainTheme.colors
    GroupOverline(
        headerTitle(h, today), Modifier.fillMaxWidth().padding(start = 16.dp, end = 16.dp, top = 10.dp),
        color = if (h.kind == BoardRow.Kind.OVERDUE) c.rose else c.t3,
    )
}

/**
 * One task in its group card (as Android's `TaskRowItem`): round check (rose ring = high priority), the title, and a mono
 * meta line: list dot + name, the due (time, or the day too in lists/Inbox/search), «yesterday» / «N d ago» in rose, the
 * sub-step count «1/3», the first two labels, the repeat icon, «not synced».
 */
@OptIn(ExperimentalLayoutApi::class, ExperimentalMaterial3Api::class)
@Composable
internal fun TaskRowItem(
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
        state = swipe, modifier = modifier,
        backgroundContent = {
            val toDone = swipe.dismissDirection == SwipeToDismissBoxValue.StartToEnd
            Row(
                segment.fillMaxSize().cardSegment(first, last, c.s2, c.line).padding(horizontal = 20.dp),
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
            .cardSegment(first, last, c.s1, c.line)
            .clickable(onClick = onOpen)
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
            val style = BrainType.mono.copy(fontSize = BrainType.mono.fontSize * 0.96f)
            val list = lists.firstOrNull { it.id == t.listId }
            val due: DueValue? = Dues.parse(f.due, zone)
            val late = if (f.done) 0 else lateDays
            val labels = f.labels.take(2)
            // shared list: who it is assigned to, as the member's initials
            val assignee = if (list?.isShared == true) f.assignedTo?.let { id -> list.members.firstOrNull { it.userId == id }?.initials?.takeIf { it.isNotBlank() } } else null
            val any = (showList && list != null) || (due != null && ((showDay && due.date != today) || due.time != null)) || late > 0 ||
                item.childCount > 0 || labels.isNotEmpty() || f.rrule != null || t.dirty || assignee != null
            if (any) FlowRow(
                horizontalArrangement = Arrangement.spacedBy(10.dp), verticalArrangement = Arrangement.spacedBy(4.dp),
                itemVerticalAlignment = Alignment.CenterVertically,
            ) {
                if (showList && list != null) Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(5.dp)) {
                    DataDot(listDot(list)); Text(list.name, style = style, color = c.t3, maxLines = 1)
                }
                if (due != null && ((showDay && due.date != today) || due.time != null)) {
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
                if (late > 0) Text(
                    if (late == 1) stringResource(Res.string.late_yesterday) else stringResource(Res.string.late_days, late),
                    style = style, color = c.rose, maxLines = 1,
                )
                if (item.childCount > 0) Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(3.dp)) {
                    Icon(Icons.Rounded.SubdirectoryArrowRight, null, tint = c.t3, modifier = Modifier.size(14.dp))
                    Text(stringResource(Res.string.subtasks_count, item.childDone, item.childCount), style = style, color = c.t3)
                }
                labels.forEach { l -> Text("#$l", style = style, color = c.t3, maxLines = 1) }
                assignee?.let { Text(it, style = style, color = c.lilac, maxLines = 1) }
                if (f.rrule != null) Icon(Icons.Rounded.Repeat, null, tint = c.t3, modifier = Modifier.size(14.dp))
                if (t.dirty) Icon(Icons.Rounded.CloudOff, stringResource(Res.string.unsynced), tint = c.t3, modifier = Modifier.size(13.dp))
            }
        }
    }
    }
}
