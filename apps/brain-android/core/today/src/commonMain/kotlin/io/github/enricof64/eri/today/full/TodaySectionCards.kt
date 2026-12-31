// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.today.full

import io.github.enricof64.eri.ui.theme.Radii
import io.github.enricof64.eri.ui.theme.BrainFontSize
import androidx.compose.animation.animateColorAsState
import androidx.compose.animation.core.tween
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.IntrinsicSize
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Cake
import androidx.compose.material.icons.rounded.CalendarMonth
import androidx.compose.material.icons.rounded.Check
import androidx.compose.material.icons.rounded.ChevronRight
import androidx.compose.material.icons.rounded.NotificationsActive
import androidx.compose.material.icons.rounded.TaskAlt
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.stateDescription
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextDecoration
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.github.enricof64.eri.shared.model.Birthday
import io.github.enricof64.eri.shared.model.BrainTask
import io.github.enricof64.eri.shared.model.CalendarEvent
import io.github.enricof64.eri.shared.model.Reminder
import io.github.enricof64.eri.shared.model.Section
import io.github.enricof64.eri.shared.model.TodayTasks
import io.github.enricof64.eri.today.CalendarColors
import io.github.enricof64.eri.today.Empty
import io.github.enricof64.eri.today.MonoMeta
import io.github.enricof64.eri.today.SectionFailure
import io.github.enricof64.eri.today.TodayDayFormats
import io.github.enricof64.eri.today.resources.*
import io.github.enricof64.eri.ui.components.BrainCard
import io.github.enricof64.eri.ui.components.BrainCardHeader
import io.github.enricof64.eri.ui.components.Overline
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import org.jetbrains.compose.resources.stringResource

// The three cards of Oggi that read the Android payload (`GET /v1/today`: calendar events, tasks in groups, people). The cards
// of the other services (weather, notifications, net worth, health, journal, location) are the ones in `today` iOS also draws.

@Composable
private fun Chevron() = Icon(Icons.Rounded.ChevronRight, null, tint = BrainTheme.colors.t3, modifier = Modifier.size(20.dp))

// ── Agenda ──────────────────────────────────────────────────────────────────

@Composable
fun AgendaSectionCard(section: Section<List<CalendarEvent>>, formats: TodayDayFormats, onOpen: () -> Unit) {
    BrainCard(onClick = onOpen) {
        BrainCardHeader(stringResource(Res.string.today_agenda_title), Icons.Rounded.CalendarMonth) { Chevron() }
        Spacer(Modifier.height(12.dp))
        when {
            section.error != null -> SectionFailure(section.error!!)
            section.value.isNullOrEmpty() -> Empty(stringResource(Res.string.card_agenda_empty))
            else -> Column(verticalArrangement = Arrangement.spacedBy(12.dp)) {
                section.value!!.sortedBy { it.start }.forEach { EventRow(it, formats) }
            }
        }
    }
}

@Composable
private fun EventRow(e: CalendarEvent, formats: TodayDayFormats) {
    val c = BrainTheme.colors
    val today = formats.isToday(e.start)
    Row(Modifier.height(IntrinsicSize.Min), horizontalArrangement = Arrangement.spacedBy(14.dp)) {
        Column(Modifier.width(58.dp)) {
            val day = if (today) null else formats.relativeDay(e.start).uppercase()
            day?.let { Text(it, style = BrainType.mono.copy(fontSize = BrainFontSize.s11_5, lineHeight = 15.5.sp), color = c.t3) }
            Text(
                if (e.allDay) stringResource(Res.string.card_all_day) else formats.time(e.start),
                style = BrainType.mono.copy(fontSize = BrainFontSize.s11_5, lineHeight = 15.5.sp),
                color = if (today) c.t1 else c.t3,
            )
        }
        Box(Modifier.width(2.dp).fillMaxHeight().clip(RoundedCornerShape(Radii.bar)).background(CalendarColors.color(e.calendar, c)))
        Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(3.dp)) {
            Text(e.summary.ifBlank { stringResource(Res.string.card_untitled) }, style = BrainType.body.copy(fontWeight = FontWeight.Medium, lineHeight = 19.5.sp), color = c.t1, maxLines = 2, overflow = TextOverflow.Ellipsis)
            val meta = listOfNotNull(e.calendar?.takeIf { it.isNotBlank() }, e.location?.takeIf { it.isNotBlank() })
            if (meta.isNotEmpty()) Text(meta.joinToString(" · "), style = BrainType.meta, color = c.t3, maxLines = 1, overflow = TextOverflow.Ellipsis)
        }
    }
}

// ── Task ────────────────────────────────────────────────────────────────────

@Composable
fun TasksSectionCard(section: Section<TodayTasks>, done: Set<String>, onToggle: (BrainTask) -> Unit, formats: TodayDayFormats, onOpen: () -> Unit) {
    val c = BrainTheme.colors
    val t = section.value
    BrainCard(onClick = onOpen) {
        BrainCardHeader(stringResource(Res.string.card_tasks_title), Icons.Rounded.TaskAlt) {
            t?.let { MonoMeta(stringResource(Res.string.card_tasks_open_count, (it.openCount - done.size).coerceAtLeast(0))) }
        }
        Spacer(Modifier.height(6.dp))
        when {
            section.error != null -> SectionFailure(section.error!!)
            t == null || (t.overdue.isEmpty() && t.dueSoon.isEmpty() && t.top.isEmpty()) -> Empty(stringResource(Res.string.card_tasks_empty))
            else -> Column {
                TaskGroup(stringResource(Res.string.card_tasks_overdue), t.overdue, done, onToggle, formats, c.rose)
                TaskGroup(stringResource(Res.string.card_tasks_this_week), t.dueSoon, done, onToggle, formats)
                TaskGroup(stringResource(Res.string.card_tasks_no_due), t.top, done, onToggle, formats)
            }
        }
    }
}

@Composable
private fun TaskGroup(title: String, tasks: List<BrainTask>, done: Set<String>, onToggle: (BrainTask) -> Unit, formats: TodayDayFormats, dot: Color? = null) {
    if (tasks.isEmpty()) return
    val c = BrainTheme.colors
    Row(Modifier.padding(top = 8.dp, bottom = 2.dp), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
        if (dot != null) Box(Modifier.size(6.dp).background(dot, CircleShape))
        Overline(title)
    }
    tasks.take(6).forEach { task -> TaskCheckRow(task, task.id in done, formats) { onToggle(task) } }
    if (tasks.size > 6) Text(stringResource(Res.string.card_tasks_more, tasks.size - 6), style = BrainType.meta, color = c.t3, modifier = Modifier.padding(top = 4.dp))
}

/** Round checkbox (20 dp, 0.2 s fill) + text; a tap completes the task (strike-through, t3). */
@Composable
private fun TaskCheckRow(task: BrainTask, checked: Boolean, formats: TodayDayFormats, onToggle: () -> Unit) {
    val c = BrainTheme.colors
    val fill by animateColorAsState(if (checked) c.t1 else Color.Transparent, tween(200), label = "check")
    val stateLabel = stringResource(if (checked) Res.string.card_task_done else Res.string.card_task_todo)
    Row(
        Modifier.fillMaxWidth().clip(RoundedCornerShape(Radii.chip))
            .clickable(role = Role.Checkbox, onClick = onToggle)
            .semantics { stateDescription = stateLabel }
            .padding(vertical = 7.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Box(
            Modifier.size(20.dp).clip(CircleShape).background(fill).border(1.5.dp, if (checked) c.t1 else c.t3, CircleShape),
            contentAlignment = Alignment.Center,
        ) { if (checked) Icon(Icons.Rounded.Check, null, tint = c.bg, modifier = Modifier.size(14.dp)) }
        Text(
            task.title, style = BrainType.bodySmall, color = if (checked) c.t3 else c.t1,
            textDecoration = if (checked) TextDecoration.LineThrough else null,
            modifier = Modifier.weight(1f), maxLines = 2, overflow = TextOverflow.Ellipsis,
        )
        task.dueDate?.takeIf { it.isNotBlank() && !it.startsWith("0001") }?.let { MonoMeta(formats.relativeDay(it)) }
    }
}

// ── Persone (birthdays and reminders: not in the design, they stay) ─────────

@Composable
fun PeopleSectionCard(birthdays: Section<List<Birthday>>, reminders: Section<List<Reminder>>, formats: TodayDayFormats, onOpen: () -> Unit) {
    val c = BrainTheme.colors
    BrainCard(onClick = onOpen) {
        BrainCardHeader(stringResource(Res.string.card_people), Icons.Rounded.Cake) { Chevron() }
        Spacer(Modifier.height(10.dp))
        Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
            birthdays.error?.let { SectionFailure(it) }
            birthdays.value.orEmpty().forEach { b ->
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                    Box(Modifier.size(6.dp).background(c.lilac, CircleShape))
                    Text(b.name ?: b.firstName ?: "?", style = BrainType.bodySmall, color = c.t1, modifier = Modifier.weight(1f))
                    b.age?.let { MonoMeta(stringResource(Res.string.card_age_years, it)) }
                }
            }
            if (!birthdays.value.isNullOrEmpty() && !reminders.value.isNullOrEmpty()) HorizontalDivider(thickness = 1.dp, color = c.line)
            reminders.error?.let { SectionFailure(it) }
            reminders.value.orEmpty().take(5).forEach { r ->
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                    Icon(Icons.Rounded.NotificationsActive, null, tint = c.t2, modifier = Modifier.size(16.dp))
                    Column(Modifier.weight(1f)) {
                        Text(r.title, style = BrainType.bodySmall, color = c.t1, maxLines = 2, overflow = TextOverflow.Ellipsis)
                        r.contactName?.let { Text(it, style = BrainType.meta, color = c.t3) }
                    }
                    MonoMeta(formats.relativeDay(r.nextExpectedDate))
                }
            }
        }
    }
}
