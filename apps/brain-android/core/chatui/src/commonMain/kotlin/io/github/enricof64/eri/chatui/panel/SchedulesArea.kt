package io.github.enricof64.eri.chatui.panel

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.OpenInBrowser
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chatui.resources.Res
import io.github.enricof64.eri.chatui.resources.panel_nav_scheduled
import io.github.enricof64.eri.chatui.resources.panel_day_mon
import io.github.enricof64.eri.chatui.resources.panel_day_tue
import io.github.enricof64.eri.chatui.resources.panel_day_wed
import io.github.enricof64.eri.chatui.resources.panel_day_thu
import io.github.enricof64.eri.chatui.resources.panel_day_fri
import io.github.enricof64.eri.chatui.resources.panel_day_sat
import io.github.enricof64.eri.chatui.resources.panel_day_sun
import io.github.enricof64.eri.chatui.resources.panel_sched_cron
import io.github.enricof64.eri.chatui.resources.panel_sched_daily
import io.github.enricof64.eri.chatui.resources.panel_sched_every_day
import io.github.enricof64.eri.chatui.resources.panel_sched_every_hour
import io.github.enricof64.eri.chatui.resources.panel_sched_every_n_hours
import io.github.enricof64.eri.chatui.resources.panel_sched_edit_web
import io.github.enricof64.eri.chatui.resources.panel_sched_open_web
import io.github.enricof64.eri.chatui.resources.panel_sched_empty
import io.github.enricof64.eri.chatui.resources.panel_sched_failed
import io.github.enricof64.eri.chatui.resources.panel_sched_next
import io.github.enricof64.eri.chatui.resources.panel_sched_paused
import io.github.enricof64.eri.chatui.resources.panel_sched_running
import io.github.enricof64.eri.chatui.resources.panel_sched_weekdays
import io.github.enricof64.eri.chatui.resources.panel_sched_weekly
import io.github.enricof64.eri.shared.automation.Schedule
import io.github.enricof64.eri.shared.automation.ScheduleSpec
import io.github.enricof64.eri.shared.automation.ScheduleWords
import io.github.enricof64.eri.shared.automation.summary
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import kotlinx.coroutines.launch
import org.jetbrains.compose.resources.stringResource

/** «Scheduled»: the person's scheduled and recurring tasks, pause or resume one, open the chat it writes to. Editing is on the web. */
class SchedulesArea : PanelArea {
    override val id: String get() = PanelRegistry.SCHEDULED
    override val icon: ImageVector get() = SchedulesIcon

    @Composable
    override fun label(): String = stringResource(Res.string.panel_nav_scheduled)

    @Composable
    override fun Page(ctx: PanelContext) {
        val c = BrainTheme.colors
        val load = rememberPanelLoad("schedules") { ctx.backend.schedules() }
        val words = ScheduleWords(
            daily = stringResource(Res.string.panel_sched_daily), weekly = stringResource(Res.string.panel_sched_weekly),
            everyHour = stringResource(Res.string.panel_sched_every_hour), everyHours = stringResource(Res.string.panel_sched_every_n_hours),
            cron = stringResource(Res.string.panel_sched_cron),
            dayNames = ScheduleSpec.DAY_KEYS.associateWith { dayName(it) },
            everyDay = stringResource(Res.string.panel_sched_every_day), weekdays = stringResource(Res.string.panel_sched_weekdays),
        )
        val scope = rememberCoroutineScope()
        var overrides by mutableStateOf(emptyMap<String, Boolean>())
        Column(Modifier.fillMaxSize().background(c.bg)) {
            PanelPageHeader(stringResource(Res.string.panel_nav_scheduled), ctx.close, subtitle = stringResource(Res.string.panel_sched_edit_web))
            // «open on the web» as Studio has it (SPEC §404.7): the page says editing is on the web, so it also gets the way there
            val uri = androidx.compose.ui.platform.LocalUriHandler.current
            val web = rememberPanelLoad("web") { ctx.backend.webUrl() }
            (web.state as? PanelLoad.Ok)?.value?.let { base ->
                Row(Modifier.padding(horizontal = 20.dp, vertical = 4.dp)) {
                    io.github.enricof64.eri.ui.components.BrainButton(stringResource(Res.string.panel_sched_open_web), onClick = { runCatching { uri.openUri(base.trimEnd('/') + "/chat.html") } },
                        filled = false, icon = Icons.Rounded.OpenInBrowser, height = 40.dp)
                }
            }
            load.Body { list ->
                if (list.isEmpty()) Text(stringResource(Res.string.panel_sched_empty), style = BrainType.body, color = c.t3, modifier = Modifier.padding(Space.xl))
                else LazyColumn(
                    contentPadding = androidx.compose.foundation.layout.PaddingValues(start = 16.dp, end = 16.dp, bottom = 28.dp),
                    verticalArrangement = Arrangement.spacedBy(10.dp),
                ) {
                    items(list, key = { it.id }) { s ->
                        val enabled = overrides[s.id] ?: s.enabled
                        ScheduleCard(s, enabled, words,
                            onOpen = s.conversationId?.let { id -> { ctx.controller.open(id) } },
                            onToggle = { on ->
                                overrides = overrides + (s.id to on)
                                scope.launch { runCatching { ctx.backend.setScheduleEnabled(s.id, on) }.onFailure { overrides = overrides + (s.id to !on) } }
                            })
                    }
                }
            }
        }
    }
}

@Composable
private fun dayName(key: String): String = stringResource(when (key) {
    "mon" -> Res.string.panel_day_mon; "tue" -> Res.string.panel_day_tue; "wed" -> Res.string.panel_day_wed
    "thu" -> Res.string.panel_day_thu; "fri" -> Res.string.panel_day_fri; "sat" -> Res.string.panel_day_sat
    else -> Res.string.panel_day_sun
})

@Composable
private fun ScheduleCard(s: Schedule, enabled: Boolean, words: ScheduleWords, onOpen: (() -> Unit)?, onToggle: (Boolean) -> Unit) {
    val c = BrainTheme.colors
    val shape = RoundedCornerShape(18.dp)
    Row(
        Modifier.fillMaxWidth().clip(shape).background(c.s1).border(BorderStroke(1.dp, c.line), shape)
            .let { if (onOpen != null) it.clickable(onClick = onOpen) else it }.padding(start = 16.dp, top = 12.dp, bottom = 12.dp, end = 8.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(3.dp)) {
            Text(s.name, style = BrainType.cardTitle, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis)
            Text(s.schedule.summary(words), style = BrainType.meta, color = c.t2)
            val line = when {
                s.running -> stringResource(Res.string.panel_sched_running)
                !enabled -> stringResource(Res.string.panel_sched_paused)
                s.lastStatus == "failed" -> stringResource(Res.string.panel_sched_failed)
                else -> s.nextRunLocal?.let { stringResource(Res.string.panel_sched_next, it) }
            }
            if (line != null) Text(line, style = BrainType.meta, color = if (s.lastStatus == "failed" && enabled) c.rose else c.t3)
        }
        Switch(checked = enabled, onCheckedChange = onToggle)
    }
}
