// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.today

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Cake
import androidx.compose.material.icons.rounded.ErrorOutline
import androidx.compose.material.icons.rounded.Event
import androidx.compose.material.icons.rounded.LockPerson
import androidx.compose.material.icons.rounded.TaskAlt
import androidx.compose.material.icons.rounded.WbSunny
import androidx.compose.material3.Checkbox
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.material3.pulltorefresh.PullToRefreshBox
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.LifecycleResumeEffect
import io.github.enricof64.eri.shared.agenda.AgendaWidgetDay
import io.github.enricof64.eri.shared.needsyou.NeedsYouItem
import io.github.enricof64.eri.shared.needsyou.NeedsYouRules
import io.github.enricof64.eri.shared.agenda.AgendaWidgetEvent
import io.github.enricof64.eri.shared.agenda.AgendaWidgetTask
import io.github.enricof64.eri.today.resources.Res
import io.github.enricof64.eri.today.resources.*
import io.github.enricof64.eri.ui.components.BrainCard
import io.github.enricof64.eri.ui.components.BrainCardHeader
import io.github.enricof64.eri.ui.components.ErrorState
import io.github.enricof64.eri.ui.components.SkeletonLine
import io.github.enricof64.eri.ui.components.TimeOfDayGreeting
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import io.github.enricof64.eri.ui.theme.TimeOfDay
import org.jetbrains.compose.resources.pluralStringResource
import org.jetbrains.compose.resources.stringArrayResource
import org.jetbrains.compose.resources.stringResource

/**
 * «Oggi» for ERI Brain on iOS (SPEC §230): the day from `/v1/agenda/widget`: the morning brief (tap = its conversation),
 * the agenda (what has ended is hidden), the tasks of the day (tick = done on the server), people. [onOpenConversation]
 * is called with the brief's conversation id. Refreshes when the app comes to the foreground and is older than five minutes.
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun TodayScreen(
    controller: TodayController,
    displayName: String?,
    onOpenConversation: (String) -> Unit,
    modifier: Modifier = Modifier,
    /** The brief has no conversation of its own (the server gave no id): a tap opens a new ERI chat (as the Android widget does: brain://eri) instead of doing nothing. */
    onOpenChat: () -> Unit = {},
    /** Scrolls with the day, above the greeting (Android: the orb, the bell, the avatar). Empty by default. */
    topBar: @Composable () -> Unit = {},
    /** Unread count of the notification inbox (the shell owns it) and where the cards lead. */
    unread: Int = 0,
    onOpenNotifications: () -> Unit = {},
    onOpenJournal: () -> Unit = {},
    /** A «Needs you» row was tapped; the default opens its conversation, anything else the ERI chat (where approvals and questions are answered). */
    onOpenNeedsYou: (NeedsYouItem) -> Unit = { if (it.action.target == "conversation" && it.action.id.isNotBlank()) onOpenConversation(it.action.id) else onOpenChat() },
) {
    val ui by controller.state.collectAsState()
    val extras by controller.extras.collectAsState()
    val done by controller.done.collectAsState()
    val taskError by controller.taskError.collectAsState()
    LifecycleResumeEffect(controller) {
        controller.refreshIfStale()
        onPauseOrDispose { }
    }
    val failedText = taskError?.let { stringResource(Res.string.today_task_failed, errorMessage(it)) }
    TodayContent(
        ui = ui,
        done = done,
        taskErrorText = failedText,
        displayName = displayName,
        nowSec = { kotlin.time.Clock.System.now().epochSeconds },
        onRefresh = controller::refresh,
        onToggleTask = { controller.consumeTaskError(); controller.toggleTask(it) },
        onOpenConversation = onOpenConversation,
        onOpenChat = onOpenChat,
        modifier = modifier,
        topBar = topBar,
        extras = extras,
        unread = unread,
        onOpenNotifications = onOpenNotifications,
        onOpenJournal = onOpenJournal,
        onOpenNeedsYou = onOpenNeedsYou,
    )
}

/** The screen from plain state (a seam for previews and tests). */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
internal fun TodayContent(
    ui: TodayUi,
    done: Set<String>,
    taskErrorText: String?,
    displayName: String?,
    nowSec: () -> Long,
    onRefresh: () -> Unit,
    onToggleTask: (String) -> Unit,
    onOpenConversation: (String) -> Unit,
    modifier: Modifier = Modifier,
    onOpenChat: () -> Unit = {},
    tod: TimeOfDay = remember { TimeOfDay.now() },
    topBar: @Composable () -> Unit = {},
    extras: TodayExtras = TodayExtras(),
    unread: Int = 0,
    onOpenNotifications: () -> Unit = {},
    onOpenJournal: () -> Unit = {},
    onOpenNeedsYou: (NeedsYouItem) -> Unit = {},
) {
    Box(modifier.fillMaxSize().background(BrainTheme.colors.bg)) {
        when (ui) {
            // the same side margin as the loaded list (its contentPadding), or the logo and the avatar touch the screen edge
            is TodayUi.Loading -> Column(Modifier.fillMaxSize().padding(horizontal = Space.margin)) {
                topBar()
                Header(null, displayName, tod, nowSec(), null)
                Skeleton()
            }
            is TodayUi.Failed -> Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                Box(Modifier.align(Alignment.TopStart).fillMaxWidth().padding(horizontal = Space.margin)) { topBar() }
                ErrorState(
                    title = stringResource(if (ui.auth) Res.string.today_error_auth_title else Res.string.today_error_title),
                    message = errorMessage(ui.kind),
                    icon = if (ui.auth) Icons.Rounded.LockPerson else Icons.Rounded.ErrorOutline,
                    actionLabel = stringResource(Res.string.today_error_retry),
                    onAction = onRefresh,
                    modifier = Modifier.widthIn(max = 480.dp),
                )
            }
            is TodayUi.Loaded -> PullToRefreshBox(isRefreshing = ui.refreshing, onRefresh = onRefresh, modifier = Modifier.fillMaxSize()) {
                Loaded(ui, done, taskErrorText, displayName, tod, nowSec(), onToggleTask, onOpenConversation, onOpenChat, topBar, extras, unread, onOpenNotifications, onOpenJournal, onOpenNeedsYou)
            }
        }
    }
}

@Composable
private fun Loaded(
    ui: TodayUi.Loaded,
    done: Set<String>,
    taskErrorText: String?,
    displayName: String?,
    tod: TimeOfDay,
    now: Long,
    onToggleTask: (String) -> Unit,
    onOpenConversation: (String) -> Unit,
    onOpenChat: () -> Unit,
    topBar: @Composable () -> Unit,
    extras: TodayExtras,
    unread: Int,
    onOpenNotifications: () -> Unit,
    onOpenJournal: () -> Unit,
    onOpenNeedsYou: (NeedsYouItem) -> Unit,
) {
    val day = ui.day
    val c = BrainTheme.colors
    LazyColumn(
        Modifier.fillMaxSize(),
        contentPadding = PaddingValues(start = Space.margin, end = Space.margin, bottom = 28.dp),
        verticalArrangement = Arrangement.spacedBy(Space.cardGap),
    ) {
        item { topBar() }
        item { Header(day, displayName, tod, now, ui.refreshError, extras.weather) }
        TodayRules.failedSections(day).takeIf { it.isNotEmpty() }?.let { failed ->
            item {
                val names = failed.map { sectionName(it) }.joinToString(", ")
                Text(stringResource(Res.string.today_sections_failed, names), style = BrainType.meta, color = c.rose, modifier = Modifier.padding(horizontal = 6.dp))
            }
        }
        // the one card of what waits for the person: first thing under the greeting, absent when empty or not offered
        extras.needsYou?.takeIf { NeedsYouRules.shown(it) }?.let { n -> item { NeedsYouCard(n, onOpenNeedsYou) } }
        TodayRules.brief(day)?.let { b ->
            item { BriefCard(b, onOpenConversation, onOpenChat) }
        }
        item { AgendaCard(day, now) }
        item { TasksCard(day, done, onToggleTask) }
        // the same order as Android's Today: weather, notifications, people, finance, health, journal
        extras.weather?.let { w -> item { WeatherCard(Extra.of(w)) } }
        extras.notifications?.takeIf { it.results.isNotEmpty() }?.let { n -> item { NotificationsHomeCard(Extra.of(n), unread, onOpenNotifications) } }
        if (day.birthdays.isNotEmpty() || day.reminders.isNotEmpty()) item { PeopleCard(day) }
        extras.finance?.let { f -> item { FinanceSnapshotCard(Extra.of(f)) } }
        extras.health?.let { h -> item { HealthSnapshotCard(Extra.of(h)) } }
        if (extras.journalLoaded) item { JournalCard(extras.journal, onOpenJournal) }
        if (taskErrorText != null) item { Text(taskErrorText, style = BrainType.meta, color = c.rose, modifier = Modifier.padding(horizontal = 6.dp)) }
        if (TodayRules.isEmptyDay(day, now)) item {
            Text(stringResource(Res.string.today_empty_all), style = BrainType.bodySmall, color = c.t3, modifier = Modifier.padding(horizontal = 6.dp))
        }
    }
}

@Composable
private fun sectionName(key: String): String = when (key) {
    "events" -> stringResource(Res.string.today_section_events)
    "tasks" -> stringResource(Res.string.today_section_tasks)
    "birthdays" -> stringResource(Res.string.today_section_birthdays)
    "reminders" -> stringResource(Res.string.today_section_reminders)
    else -> key
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun Header(day: AgendaWidgetDay?, displayName: String?, tod: TimeOfDay, now: Long, refreshError: ErrorKind?, weather: io.github.enricof64.eri.shared.model.Weather? = null) {
    val c = BrainTheme.colors
    val greeting = stringResource(
        when (tod) {
            TimeOfDay.MATTINA -> Res.string.today_greeting_morning
            TimeOfDay.POMERIGGIO -> Res.string.today_greeting_afternoon
            TimeOfDay.SERA -> Res.string.today_greeting_evening
            TimeOfDay.NOTTE -> Res.string.today_greeting_night
        },
    )
    Column(Modifier.padding(start = 6.dp, end = 6.dp, top = 26.dp, bottom = 14.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        longDate(day?.date)?.let { Text(it.uppercase(), style = BrainType.overline, color = c.t2) }
        TimeOfDayGreeting(tod, displayName, greeting = greeting)
        if (day != null) {
            val n = TodayRules.counts(day, now)
            FlowRow(Modifier.padding(top = 8.dp), horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                val temp = weather?.current?.temp
                if (temp != null) Chip(weatherIcon(weather.current.code, weather.current.isDay), deg(temp) + " · " + weather.current.text.lowercase())
                else day.weather?.takeIf { it.isNotBlank() }?.let { Chip(Icons.Rounded.WbSunny, it) }
                Chip(Icons.Rounded.Event, pluralStringResource(Res.plurals.today_chip_events, n.events, n.events))
                Chip(Icons.Rounded.TaskAlt, pluralStringResource(Res.plurals.today_chip_tasks, n.tasks, n.tasks))
                if (n.overdue > 0) Chip(Icons.Rounded.ErrorOutline, pluralStringResource(Res.plurals.today_chip_overdue, n.overdue, n.overdue), dot = c.rose)
                if (n.birthdays > 0) Chip(Icons.Rounded.Cake, pluralStringResource(Res.plurals.today_chip_birthdays, n.birthdays, n.birthdays))
            }
        }
        if (refreshError != null) Text(stringResource(Res.string.today_refresh_failed, errorMessage(refreshError)), style = BrainType.meta, color = c.rose)
    }
}

/** «Monday, 16 November» from the server's date; null when there is none (the header then has no date line). */
@Composable
private fun longDate(iso: String?): String? {
    val p = TodayRules.dateParts(iso) ?: return null
    val weekdays = stringArrayResource(Res.array.today_weekdays)
    val months = stringArrayResource(Res.array.today_months)
    return stringResource(Res.string.today_long_date, weekdays[p.weekday], p.day, months[p.month - 1])
}

@Composable
private fun Chip(icon: ImageVector, text: String, dot: androidx.compose.ui.graphics.Color? = null) {
    val c = BrainTheme.colors
    Row(
        Modifier.height(30.dp).clip(CircleShape).background(c.glass, CircleShape)
            .padding(horizontal = 11.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(6.dp),
    ) {
        if (dot != null) Box(Modifier.size(6.dp).background(dot, CircleShape))
        Icon(icon, null, tint = c.t2, modifier = Modifier.size(16.dp))
        Text(text, style = BrainType.label, color = c.t2, maxLines = 1, overflow = TextOverflow.Ellipsis)
    }
}

@Composable
private fun BriefCard(b: BriefLine, onOpen: (String) -> Unit, onOpenChat: () -> Unit) {
    val c = BrainTheme.colors
    val id = b.conversationId
    BrainCard(onClick = { if (id != null) onOpen(id) else onOpenChat() }) {
        BrainCardHeader(stringResource(Res.string.today_brief_title))
        Spacer(Modifier.height(8.dp))
        Text(b.text, style = BrainType.body, color = c.t1)
        run {
            Spacer(Modifier.height(8.dp))
            Text(stringResource(Res.string.today_brief_open), style = BrainType.label, color = c.t2)
        }
    }
}

@Composable
private fun AgendaCard(day: AgendaWidgetDay, now: Long) {
    val c = BrainTheme.colors
    val events = TodayRules.visibleEvents(day, now)
    BrainCard {
        BrainCardHeader(stringResource(Res.string.today_agenda_title), Icons.Rounded.Event)
        Spacer(Modifier.height(10.dp))
        if (events.isEmpty()) {
            Text(stringResource(Res.string.today_agenda_empty), style = BrainType.bodySmall, color = c.t3)
        } else {
            Column(verticalArrangement = Arrangement.spacedBy(12.dp)) { events.forEach { EventRow(it, now) } }
        }
    }
}

@Composable
private fun EventRow(e: AgendaWidgetEvent, now: Long) {
    val c = BrainTheme.colors
    val state = TodayRules.state(e, now)
    Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
        Column(Modifier.width(64.dp).alpha(if (state == EventState.ENDED) 0.5f else 1f)) {
            when {
                e.allDay -> Text(stringResource(Res.string.today_event_all_day), style = BrainType.label, color = c.t2)
                TodayRules.startedBeforeToday(e) -> Text(stringResource(Res.string.today_event_continues), style = BrainType.label, color = c.t2)
                else -> {
                    Text(e.time.orEmpty(), style = BrainType.label, color = c.t1)
                    e.endTime?.let { Text(it, style = BrainType.meta, color = c.t3) }
                }
            }
        }
        Column(Modifier.weight(1f).alpha(if (state == EventState.ENDED) 0.5f else 1f)) {
            Text(e.title, style = BrainType.body, color = c.t1)
            e.place?.takeIf { it.isNotBlank() }?.let { Text(it, style = BrainType.meta, color = c.t3, maxLines = 1, overflow = TextOverflow.Ellipsis) }
        }
        if (state == EventState.NOW) Text(stringResource(Res.string.today_event_now), style = BrainType.label, color = c.amber)
    }
}

@Composable
private fun TasksCard(day: AgendaWidgetDay, done: Set<String>, onToggle: (String) -> Unit) {
    val c = BrainTheme.colors
    BrainCard {
        BrainCardHeader(stringResource(Res.string.today_tasks_title), Icons.Rounded.TaskAlt)
        Spacer(Modifier.height(6.dp))
        if (day.tasks.isEmpty()) {
            Text(stringResource(Res.string.today_tasks_empty), style = BrainType.bodySmall, color = c.t3, modifier = Modifier.padding(top = 4.dp))
        } else {
            day.tasks.forEach { TaskRow(it, it.id in done, onToggle) }
            if (day.tasksMore > 0) Text(stringResource(Res.string.today_tasks_more, day.tasksMore), style = BrainType.meta, color = c.t3, modifier = Modifier.padding(top = 6.dp))
        }
    }
}

@Composable
private fun TaskRow(t: AgendaWidgetTask, ticked: Boolean, onToggle: (String) -> Unit) {
    val c = BrainTheme.colors
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
        // a task the server gave no id for cannot be ticked from here
        Checkbox(checked = ticked, onCheckedChange = { onToggle(t.id) }, enabled = t.id.isNotBlank())
        Column(Modifier.weight(1f)) {
            Text(
                t.title, style = BrainType.body,
                color = if (ticked) c.t3 else c.t1,
                textDecoration = if (ticked) androidx.compose.ui.text.style.TextDecoration.LineThrough else null,
            )
            if (t.overdue) Text(stringResource(Res.string.today_task_overdue), style = BrainType.meta, color = c.rose)
            else t.time?.let { Text(it, style = BrainType.meta, color = c.t3) }
        }
    }
}

@Composable
private fun PeopleCard(day: AgendaWidgetDay) {
    val c = BrainTheme.colors
    BrainCard {
        BrainCardHeader(stringResource(Res.string.today_people_title), Icons.Rounded.Cake)
        Spacer(Modifier.height(10.dp))
        Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
            day.birthdays.forEach { b ->
                val age = b.age
                Text(
                    if (age != null) stringResource(Res.string.today_birthday_age, b.name, age) else stringResource(Res.string.today_birthday, b.name),
                    style = BrainType.body, color = c.t1,
                )
            }
            day.reminders.forEach { Text(it.title, style = BrainType.body, color = c.t1) }
        }
    }
}

@Composable
private fun Skeleton() {
    Column(Modifier.fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(Space.cardGap)) {
        repeat(3) {
            BrainCard {
                SkeletonLine(0.4f, height = 16.dp)
                Spacer(Modifier.height(12.dp))
                SkeletonLine(0.9f)
                Spacer(Modifier.height(8.dp))
                SkeletonLine(0.7f)
            }
        }
    }
}

/** The one short sentence for an [ErrorKind] (localized): what the screens show instead of an exception's text. */
@Composable
fun errorMessage(kind: ErrorKind): String = when (kind) {
    // the one sentence in which the assistant speaks: it takes the person's own name for it
    ErrorKind.TIMEOUT -> stringResource(Res.string.err_timeout, io.github.enricof64.eri.ui.theme.assistantLabel())
    ErrorKind.OFFLINE -> stringResource(Res.string.err_offline)
    ErrorKind.AUTH -> stringResource(Res.string.err_auth)
    ErrorKind.SERVER -> stringResource(Res.string.err_server)
    ErrorKind.OTHER -> stringResource(Res.string.err_other)
}
