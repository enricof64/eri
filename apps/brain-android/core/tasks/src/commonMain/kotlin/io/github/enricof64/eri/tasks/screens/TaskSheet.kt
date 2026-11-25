package io.github.enricof64.eri.tasks.screens

import io.github.enricof64.eri.tasks.ui.TasksEnv
import io.github.enricof64.eri.tasks.ui.TasksModel
import io.github.enricof64.eri.tasks.ui.TasksState
import io.github.enricof64.eri.tasks.ui.TasksDev
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Add
import androidx.compose.material.icons.rounded.AutoAwesome
import androidx.compose.material.icons.rounded.Edit
import androidx.compose.material.icons.rounded.Event
import androidx.compose.material.icons.rounded.Flag
import androidx.compose.material.icons.rounded.Repeat
import androidx.compose.material.icons.rounded.Schedule
import androidx.compose.material.icons.rounded.Snooze
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.SheetState
import androidx.compose.material3.Text
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.style.TextDecoration
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.github.enricof64.eri.tasks.data.LocalList
import io.github.enricof64.eri.tasks.data.LocalTask
import io.github.enricof64.eri.tasks.domain.DueValue
import io.github.enricof64.eri.tasks.domain.Dues
import io.github.enricof64.eri.tasks.domain.RecurrenceRules
import io.github.enricof64.eri.tasks.resources.Res
import io.github.enricof64.eri.tasks.resources.*
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.components.EriOrb
import io.github.enricof64.eri.ui.components.OrbMode
import io.github.enricof64.eri.ui.components.OrbStyle
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import kotlinx.datetime.LocalDate
import kotlinx.datetime.TimeZone
import org.jetbrains.compose.resources.stringResource

/**
 * The task's detail sheet (as Android's `TaskSheet`): a radius-28 bottom sheet over the list with the check and the title,
 * the chips (date, time, list, priority, repeat), the sub-steps (tick, add one) and two actions: «Tomorrow» (snooze, same
 * time) and «Break into steps» (ERI writes the sub-steps; [onSplit] null = not offered, then the button opens the full
 * editor). The pencil and every chip open the full editor (notes, reminders, labels, repeat, delete...).
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun TaskSheet(
    task: LocalTask,
    subs: List<LocalTask>,
    list: LocalList?,
    today: LocalDate,
    zone: TimeZone,
    lateDays: Int,
    onDismiss: () -> Unit,
    onToggle: (LocalTask) -> Unit,
    onAddSub: (String) -> Unit,
    onSnooze: () -> Unit,
    onEdit: () -> Unit,
    splitting: Boolean = false,
    onSplit: (() -> Unit)? = null,
    /** The profile's user id: «→ you» on a shared list. */
    me: String? = null,
    sheetState: SheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true),
) {
    val c = BrainTheme.colors
    ModalBottomSheet(
        onDismissRequest = onDismiss,
        sheetState = sheetState,
        shape = RoundedCornerShape(topStart = 28.dp, topEnd = 28.dp),
        containerColor = c.bg,
        contentColor = c.t1,
        scrimColor = Color.Black.copy(alpha = 0.45f),
        tonalElevation = 0.dp,
        dragHandle = { Box(Modifier.padding(top = 10.dp).size(width = 36.dp, height = 4.dp).clip(RoundedCornerShape(2.dp)).background(c.s3)) },
    ) {
        TaskSheetContent(task, subs, list, today, zone, lateDays, onToggle, onAddSub, onSnooze, onEdit, splitting, onSplit, me)
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
fun TaskSheetContent(
    task: LocalTask,
    subs: List<LocalTask>,
    list: LocalList?,
    today: LocalDate,
    zone: TimeZone,
    lateDays: Int,
    onToggle: (LocalTask) -> Unit,
    onAddSub: (String) -> Unit,
    onSnooze: () -> Unit,
    onEdit: () -> Unit,
    splitting: Boolean = false,
    onSplit: (() -> Unit)? = null,
    me: String? = null,
) {
    val c = BrainTheme.colors
    val f = task.fields
    val readonly = list?.readonly == true
    val due: DueValue? = Dues.parse(f.due, zone)
    val late = if (f.done) 0 else lateDays
    Column(
        Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).imePadding().navigationBarsPadding()
            .padding(start = 20.dp, end = 20.dp, top = 16.dp, bottom = 26.dp),
        verticalArrangement = Arrangement.spacedBy(16.dp),
    ) {
        Row(verticalAlignment = Alignment.Top, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
            RoundCheck(f.done, onClick = if (readonly) null else ({ onToggle(task) }), size = 24.dp, modifier = Modifier.padding(top = 3.dp),
                urgent = f.priority >= 3 && !f.done, description = stringResource(if (f.done) Res.string.action_undone else Res.string.action_done))
            Text(
                f.title,
                style = BrainType.body.copy(fontSize = 21.sp, lineHeight = 26.sp, fontWeight = FontWeight.SemiBold, letterSpacing = (-0.4).sp),
                color = if (f.done) c.t3 else c.t1, textDecoration = if (f.done) TextDecoration.LineThrough else null, modifier = Modifier.weight(1f),
            )
            if (onSplit != null) IconButton(onClick = onEdit, modifier = Modifier.size(32.dp)) {
                Icon(Icons.Rounded.Edit, stringResource(Res.string.sheet_edit), tint = c.t2, modifier = Modifier.size(19.dp))
            }
        }
        // chips: a tap opens the full editor (date and time pickers, list, priority...)
        FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            MetaChip(if (due == null) stringResource(Res.string.no_due) else sheetDay(due.date, late, today), Icons.Rounded.Event,
                if (late > 0) c.rose else c.t2, outlined = true, height = 32.dp, onClick = onEdit)
            due?.time?.let { t -> MetaChip(hhmm(t.hour, t.minute), Icons.Rounded.Schedule, c.t2, outlined = true, height = 32.dp, onClick = onEdit) }
            if (list != null) MetaChip(list.name, null, listDot(list), outlined = true, height = 32.dp, onClick = onEdit, dot = true)
            if (f.priority > 0) MetaChip(
                stringResource(when (f.priority) { 3 -> Res.string.priority_high_long; 2 -> Res.string.priority_medium; else -> Res.string.priority_low }),
                Icons.Rounded.Flag, if (f.priority >= 3) c.rose else c.t2, outlined = true, height = 32.dp, onClick = onEdit,
            )
            f.rrule?.let { r -> MetaChip(RecurrenceRules.describe(r, isItalian()) ?: r, Icons.Rounded.Repeat, c.t2, outlined = true, height = 32.dp, onClick = onEdit) }
            if (list?.isShared == true) assigneeLabel(task, list, me)?.let { a ->
                MetaChip(a, null, c.t2, outlined = true, height = 32.dp, onClick = onEdit)
            }
        }
        if (list?.isShared == true) attributionLine(task, list, me)?.let { Text(it, style = BrainType.meta, color = c.t3) }
        if (f.notes.isNotBlank()) Text(f.notes, style = BrainType.bodySmall, color = c.t2, maxLines = 5, overflow = TextOverflow.Ellipsis,
            modifier = Modifier.clickable(onClick = onEdit))

        SubSteps(subs, readonly, onToggle, onAddSub)

        if (splitting) Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
            EriOrb(size = 26.dp, mode = OrbMode.THINKING, style = OrbStyle.Avatar)
            Text(stringResource(Res.string.split_thinking), style = BrainType.bodySmall, color = c.t3)
        }
        if (readonly) Text(stringResource(Res.string.read_only_list), style = BrainType.meta, color = c.t3)
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            BrainButton(stringResource(Res.string.action_snooze), onClick = onSnooze, filled = false, icon = Icons.Rounded.Snooze,
                height = 46.dp, enabled = !readonly && !f.done, modifier = Modifier.weight(1f))
            if (onSplit != null) BrainButton(stringResource(Res.string.split_steps), onClick = onSplit, filled = true, icon = Icons.Rounded.AutoAwesome,
                height = 46.dp, enabled = !readonly && !splitting, modifier = Modifier.weight(1f))
            else BrainButton(stringResource(Res.string.sheet_edit), onClick = onEdit, filled = true, icon = Icons.Rounded.Edit,
                height = 46.dp, modifier = Modifier.weight(1f))
        }
    }
}

/** The sub-steps card (radius 18) with a last row to add one. */
@Composable
private fun SubSteps(subs: List<LocalTask>, readonly: Boolean, onToggle: (LocalTask) -> Unit, onAdd: (String) -> Unit) {
    val c = BrainTheme.colors
    var draft by remember { mutableStateOf("") }
    if (subs.isEmpty() && readonly) return
    Column(Modifier.fillMaxWidth()) {
        val showAdd = !readonly
        subs.forEachIndexed { i, s ->
            val last = i == subs.lastIndex && !showAdd
            Row(
                Modifier.fillMaxWidth().cardSegment(first = i == 0, last = last, fill = c.s1, line = c.line, radius = 18.dp)
                    .clickable(enabled = !readonly) { onToggle(s) }.padding(horizontal = 14.dp, vertical = 11.dp),
                verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp),
            ) {
                RoundCheck(s.fields.done, onClick = null, size = 18.dp)
                Text(s.fields.title, style = BrainType.bodySmall, color = if (s.fields.done) c.t3 else c.t1,
                    textDecoration = if (s.fields.done) TextDecoration.LineThrough else null)
            }
        }
        if (showAdd) {
            val hint = stringResource(Res.string.subtask_add)
            Row(
                Modifier.fillMaxWidth().cardSegment(first = subs.isEmpty(), last = true, fill = if (subs.isEmpty()) Color.Transparent else c.s1,
                    line = if (subs.isEmpty()) c.line2 else c.line, radius = 18.dp).padding(horizontal = 14.dp, vertical = 4.dp).height(38.dp),
                verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp),
            ) {
                Icon(Icons.Rounded.Add, null, tint = c.t3, modifier = Modifier.size(18.dp))
                Box(Modifier.weight(1f), contentAlignment = Alignment.CenterStart) {
                    if (draft.isEmpty()) Text(hint, style = BrainType.bodySmall, color = c.t3)
                    BasicTextField(
                        draft, { draft = it }, singleLine = true, textStyle = BrainType.bodySmall.copy(color = c.t1), cursorBrush = SolidColor(c.t1),
                        keyboardOptions = KeyboardOptions(imeAction = ImeAction.Done),
                        keyboardActions = KeyboardActions(onDone = { onAdd(draft); draft = "" }),
                        modifier = Modifier.fillMaxWidth().semantics { contentDescription = hint },
                    )
                }
            }
        }
    }
}

/** «Today», «Tomorrow», «Yesterday», «2 days ago», else the date. */
@Composable
private fun sheetDay(d: LocalDate, late: Int, today: LocalDate): String = when {
    late == 1 -> stringResource(Res.string.sheet_yesterday)
    late > 1 -> stringResource(Res.string.sheet_days_ago, late)
    else -> dayChip(d, today)
}
