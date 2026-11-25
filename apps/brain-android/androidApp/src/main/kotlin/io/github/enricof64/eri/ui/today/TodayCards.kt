package io.github.enricof64.eri.ui.today

import io.github.enricof64.eri.R
import androidx.compose.ui.res.stringResource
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
import androidx.compose.material.icons.automirrored.rounded.TrendingDown
import androidx.compose.material.icons.automirrored.rounded.TrendingUp
import androidx.compose.material.icons.rounded.AcUnit
import androidx.compose.material.icons.rounded.AccountBalanceWallet
import androidx.compose.material.icons.rounded.Cake
import androidx.compose.material.icons.rounded.CalendarMonth
import androidx.compose.material.icons.rounded.Check
import androidx.compose.material.icons.rounded.ChevronRight
import androidx.compose.material.icons.rounded.Cloud
import androidx.compose.material.icons.rounded.Dehaze
import androidx.compose.material.icons.rounded.ErrorOutline
import androidx.compose.material.icons.rounded.Favorite
import androidx.compose.material.icons.automirrored.rounded.MenuBook
import androidx.compose.material.icons.rounded.MyLocation
import androidx.compose.material.icons.rounded.NightsStay
import androidx.compose.material.icons.rounded.Notifications
import androidx.compose.material.icons.rounded.NotificationsActive
import androidx.compose.material.icons.rounded.TaskAlt
import androidx.compose.material.icons.rounded.Thunderstorm
import androidx.compose.material.icons.rounded.Umbrella
import androidx.compose.material.icons.rounded.WbCloudy
import androidx.compose.material.icons.rounded.WbSunny
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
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
import io.github.enricof64.eri.shared.model.CurrentLocation
import io.github.enricof64.eri.shared.model.Finance
import io.github.enricof64.eri.shared.model.Health
import io.github.enricof64.eri.shared.model.InboxCategory
import io.github.enricof64.eri.shared.model.InboxPage
import io.github.enricof64.eri.shared.model.JournalEntry
import io.github.enricof64.eri.shared.model.Reminder
import io.github.enricof64.eri.shared.model.Section
import io.github.enricof64.eri.shared.model.TodayTasks
import io.github.enricof64.eri.shared.model.Weather
import io.github.enricof64.eri.ui.Extra
import io.github.enricof64.eri.ui.components.BrainCard
import io.github.enricof64.eri.ui.components.BrainCardHeader
import io.github.enricof64.eri.ui.components.BrainRing
import io.github.enricof64.eri.ui.components.BrainSparkline
import io.github.enricof64.eri.ui.components.Overline
import io.github.enricof64.eri.ui.components.SkeletonLine
import io.github.enricof64.eri.ui.sections.AppSection
import io.github.enricof64.eri.ui.sections.Money
import io.github.enricof64.eri.ui.sections.SectionNav
import io.github.enricof64.eri.ui.sections.fmt1
import io.github.enricof64.eri.ui.theme.BrainPalette
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import java.util.Locale
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.today.resources.Res as TodayRes
import io.github.enricof64.eri.today.resources.*

/** Apre una sezione dalla home (stesso canale dei deep link). */
fun openSection(s: AppSection) = SectionNav.open(SectionNav.Request(s))

/** Icona del tempo dal codice WMO di Open-Meteo. */
fun weatherIcon(code: Int?, isDay: Boolean = true): ImageVector = when (code) {
    null -> Icons.Rounded.Cloud
    0, 1 -> if (isDay) Icons.Rounded.WbSunny else Icons.Rounded.NightsStay
    2 -> Icons.Rounded.WbCloudy
    3 -> Icons.Rounded.Cloud
    45, 48 -> Icons.Rounded.Dehaze
    in 71..77, 85, 86 -> Icons.Rounded.AcUnit
    in 95..99 -> Icons.Rounded.Thunderstorm
    else -> Icons.Rounded.Umbrella
}

private fun deg(v: Double?) = v?.let { "${Math.round(it)}°" } ?: "—"

/**
 * Colour of a calendar (data mapping of DESIGN.md): Family = aqua, Work =
 * lilac, Personal (and anything else) = amber. Pure, unit-tested.
 */
object CalendarColors {
    enum class Kind { FAMILY, WORK, PERSONAL }

    fun kind(calendar: String?): Kind {
        val n = calendar.orEmpty().lowercase()
        return when {
            listOf("family", "famiglia", "famille", "casa").any { it in n } -> Kind.FAMILY // i18n-ok: calendar-name keywords
            listOf("work", "lavoro", "travail", "ufficio").any { it in n } -> Kind.WORK // i18n-ok: calendar-name keywords
            else -> Kind.PERSONAL
        }
    }

    fun color(calendar: String?, p: BrainPalette): Color = when (kind(calendar)) {
        Kind.FAMILY -> p.family
        Kind.WORK -> p.work
        Kind.PERSONAL -> p.personal
    }
}

/** Dot colour of a notification by category (accents for data only). */
fun notificationColor(cat: InboxCategory, p: BrainPalette): Color = when (cat) {
    InboxCategory.BRIEFING -> p.amber
    InboxCategory.REMINDER -> p.lilac
    InboxCategory.ALERT -> p.rose
    InboxCategory.MESSAGE -> p.aqua
    InboxCategory.APPROVAL -> p.amber
    InboxCategory.JOB -> p.aqua
}

@Composable
private fun Chevron() = Icon(Icons.Rounded.ChevronRight, null, tint = BrainTheme.colors.t3, modifier = Modifier.size(20.dp))

@Composable
private fun MonoMeta(text: String, color: Color = BrainTheme.colors.t3) = Text(text, style = BrainType.mono, color = color, maxLines = 1)

@Composable
internal fun SectionFailure(error: String) {
    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        Icon(Icons.Rounded.ErrorOutline, null, tint = BrainTheme.colors.rose, modifier = Modifier.size(16.dp))
        Text(stringResource(TodayRes.string.card_section_unavailable, error), style = BrainType.meta, color = BrainTheme.colors.t2, maxLines = 3, overflow = TextOverflow.Ellipsis)
    }
}

@Composable
private fun Empty(text: String) = Text(text, style = BrainType.bodySmall, color = BrainTheme.colors.t2)

/** Riquadro in caricamento o in errore, uguale per tutti gli extra. */
@Composable
private fun <T> ExtraBody(e: Extra<T>, content: @Composable (T) -> Unit) {
    val v = e.value
    when {
        v != null -> content(v)
        e.loading -> Column(verticalArrangement = Arrangement.spacedBy(8.dp)) { SkeletonLine(0.6f, height = 22.dp); SkeletonLine(0.85f) }
        else -> Text(stringResource(TodayRes.string.card_unavailable, e.error ?: stringResource(TodayRes.string.card_error_generic)), style = BrainType.meta, color = BrainTheme.colors.t2, maxLines = 3, overflow = TextOverflow.Ellipsis)
    }
}

// ── Agenda ──────────────────────────────────────────────────────────────────

@Composable
fun AgendaCard(section: Section<List<CalendarEvent>>) {
    BrainCard(onClick = { openSection(AppSection.CALENDARIO) }) {
        BrainCardHeader(stringResource(R.string.section_calendar), Icons.Rounded.CalendarMonth) { Chevron() }
        Spacer(Modifier.height(12.dp))
        when {
            section.error != null -> SectionFailure(section.error!!)
            section.value.isNullOrEmpty() -> Empty(stringResource(TodayRes.string.card_agenda_empty))
            else -> Column(verticalArrangement = Arrangement.spacedBy(12.dp)) {
                section.value!!.sortedBy { it.start }.forEach { EventRow(it) }
            }
        }
    }
}

@Composable
private fun EventRow(e: CalendarEvent) {
    val c = BrainTheme.colors
    val today = ItFormat.isToday(e.start)
    Row(Modifier.height(IntrinsicSize.Min), horizontalArrangement = Arrangement.spacedBy(14.dp)) {
        Column(Modifier.width(58.dp)) {
            val day = if (today) null else ItFormat.relativeDay(e.start).uppercase()
            day?.let { Text(it, style = BrainType.mono.copy(fontSize = 11.5.sp, lineHeight = 15.5.sp), color = c.t3) }
            Text(
                if (e.allDay) stringResource(TodayRes.string.card_all_day) else ItFormat.time(e.start),
                style = BrainType.mono.copy(fontSize = 11.5.sp, lineHeight = 15.5.sp),
                color = if (today) c.t1 else c.t3,
            )
        }
        Box(Modifier.width(2.dp).fillMaxHeight().clip(RoundedCornerShape(2.dp)).background(CalendarColors.color(e.calendar, c)))
        Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(3.dp)) {
            Text(e.summary.ifBlank { stringResource(TodayRes.string.card_untitled) }, style = BrainType.body.copy(fontWeight = FontWeight.Medium, lineHeight = 19.5.sp), color = c.t1, maxLines = 2, overflow = TextOverflow.Ellipsis)
            val meta = listOfNotNull(e.calendar?.takeIf { it.isNotBlank() }, e.location?.takeIf { it.isNotBlank() })
            if (meta.isNotEmpty()) Text(meta.joinToString(" · "), style = BrainType.meta, color = c.t3, maxLines = 1, overflow = TextOverflow.Ellipsis)
        }
    }
}

// ── Task ────────────────────────────────────────────────────────────────────

@Composable
fun TasksCard(section: Section<TodayTasks>, done: Set<String>, onToggle: (BrainTask) -> Unit) {
    val c = BrainTheme.colors
    val t = section.value
    BrainCard(onClick = { openSection(AppSection.TASK) }) {
        BrainCardHeader(stringResource(R.string.section_task), Icons.Rounded.TaskAlt) {
            t?.let { MonoMeta(stringResource(TodayRes.string.card_tasks_open_count, (it.openCount - done.size).coerceAtLeast(0))) }
        }
        Spacer(Modifier.height(6.dp))
        when {
            section.error != null -> SectionFailure(section.error!!)
            t == null || (t.overdue.isEmpty() && t.dueSoon.isEmpty() && t.top.isEmpty()) -> Empty(stringResource(TodayRes.string.card_tasks_empty))
            else -> Column {
                TaskGroup(stringResource(TodayRes.string.card_tasks_overdue), t.overdue, done, onToggle, c.rose)
                TaskGroup(stringResource(TodayRes.string.card_tasks_this_week), t.dueSoon, done, onToggle)
                TaskGroup(stringResource(TodayRes.string.card_tasks_no_due), t.top, done, onToggle)
            }
        }
    }
}

@Composable
private fun TaskGroup(title: String, tasks: List<BrainTask>, done: Set<String>, onToggle: (BrainTask) -> Unit, dot: Color? = null) {
    if (tasks.isEmpty()) return
    val c = BrainTheme.colors
    Row(Modifier.padding(top = 8.dp, bottom = 2.dp), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
        if (dot != null) Box(Modifier.size(6.dp).background(dot, CircleShape))
        Overline(title)
    }
    tasks.take(6).forEach { task -> TaskCheckRow(task, task.id in done) { onToggle(task) } }
    if (tasks.size > 6) Text("+${tasks.size - 6} altri", style = BrainType.meta, color = c.t3, modifier = Modifier.padding(top = 4.dp))
}

/** Round checkbox (20 dp, 0.2 s fill) + text; a tap completes the task (strike-through, t3). */
@Composable
private fun TaskCheckRow(task: BrainTask, checked: Boolean, onToggle: () -> Unit) {
    val c = BrainTheme.colors
    val fill by animateColorAsState(if (checked) c.t1 else Color.Transparent, tween(200), label = "check")
    val stateLabel = stringResource(if (checked) R.string.card_task_done else R.string.card_task_todo)
    Row(
        Modifier.fillMaxWidth().clip(RoundedCornerShape(10.dp))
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
        task.dueDate?.takeIf { it.isNotBlank() && !it.startsWith("0001") }?.let { MonoMeta(ItFormat.relativeDay(it)) }
    }
}

// ── Meteo ───────────────────────────────────────────────────────────────────

@Composable
fun WeatherCard(e: Extra<Weather>) {
    val c = BrainTheme.colors
    val w = e.value
    val weatherTitle = stringResource(TodayRes.string.card_weather)
    BrainCard {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
            Icon(weatherIcon(w?.current?.code, w?.current?.isDay ?: true), null, tint = c.t2, modifier = Modifier.size(20.dp))
            Text(
                androidx.compose.ui.text.buildAnnotatedString {
                    append(weatherTitle)
                    w?.place?.let { p -> withStyleSpan(c.t3) { append(" · $p") } }
                },
                style = BrainType.cardTitle, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis,
            )
        }
        Spacer(Modifier.height(14.dp))
        ExtraBody(e) { wx ->
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(14.dp)) {
                Text(deg(wx.current.temp), style = BrainType.display.copy(fontSize = 46.sp, lineHeight = 46.sp, fontWeight = FontWeight.Light, letterSpacing = (-2).sp), color = c.t1)
                Column(verticalArrangement = Arrangement.spacedBy(3.dp)) {
                    Text(wx.current.text.replaceFirstChar { it.uppercase() }, style = BrainType.body.copy(fontWeight = FontWeight.Medium), color = c.t1)
                    Text(stringResource(TodayRes.string.card_weather_feels, deg(wx.current.feels)) + (wx.current.wind?.let { " · " + stringResource(TodayRes.string.card_weather_wind, Math.round(it).toInt()) } ?: ""), style = BrainType.meta, color = c.t3)
                }
            }
            if (wx.daily.isNotEmpty()) {
                Spacer(Modifier.height(14.dp))
                HorizontalDivider(thickness = 1.dp, color = c.line)
                Spacer(Modifier.height(12.dp))
                Row(Modifier.fillMaxWidth()) {
                    wx.daily.take(4).forEachIndexed { i, d ->
                        Column(Modifier.weight(1f), horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(6.dp)) {
                            Text(
                                if (i == 0) stringResource(R.string.nav_today) else java.time.LocalDate.parse(d.date).dayOfWeek
                                    .getDisplayName(java.time.format.TextStyle.SHORT, androidx.compose.ui.text.intl.Locale.current.platformLocale).replaceFirstChar { it.uppercase() },
                                style = BrainType.label.copy(fontSize = 11.5.sp), color = c.t3,
                            )
                            Icon(weatherIcon(d.code), null, tint = c.t2, modifier = Modifier.size(20.dp))
                            Text(
                                androidx.compose.ui.text.buildAnnotatedString {
                                    append(deg(d.max)); append(" ")
                                    withStyleSpan(c.t3) { append(deg(d.min)) }
                                },
                                style = BrainType.mono, color = c.t1,
                            )
                            d.rainPct?.takeIf { it >= 30 }?.let { Text("$it%", style = BrainType.mono.copy(fontSize = 11.sp), color = c.aqua) }
                        }
                    }
                }
            }
        }
    }
}

private inline fun androidx.compose.ui.text.AnnotatedString.Builder.withStyleSpan(color: Color, block: androidx.compose.ui.text.AnnotatedString.Builder.() -> Unit) {
    val i = pushStyle(androidx.compose.ui.text.SpanStyle(color = color, fontWeight = FontWeight.Normal))
    block()
    pop(i)
}

// ── Notifiche ───────────────────────────────────────────────────────────────

@Composable
fun NotificationsHomeCard(e: Extra<InboxPage>, unread: Int) {
    val page = e.value
    if (e.hidden || (page != null && page.results.isEmpty())) return
    val c = BrainTheme.colors
    BrainCard(onClick = { openSection(AppSection.NOTIFICHE) }) {
        BrainCardHeader(stringResource(TodayRes.string.nav_notifications), Icons.Rounded.Notifications) {
            if (unread > 0) MonoMeta(stringResource(TodayRes.string.card_notif_new, unread), c.t1)
            Chevron()
        }
        Spacer(Modifier.height(12.dp))
        ExtraBody(e) { p ->
            Column(verticalArrangement = Arrangement.spacedBy(12.dp)) {
                p.results.take(3).forEach { n ->
                    Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                        Box(Modifier.padding(top = 7.dp).size(6.dp).background(if (n.read) c.s3 else notificationColor(n.kind, c), CircleShape))
                        Column(verticalArrangement = Arrangement.spacedBy(2.dp)) {
                            Text(n.title.ifBlank { n.body.take(60) }, style = BrainType.bodySmall.copy(fontSize = 13.5.sp, fontWeight = FontWeight.Medium), color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis)
                            if (n.body.isNotBlank() && n.title.isNotBlank()) Text(n.body, style = BrainType.meta, color = c.t3, maxLines = 2, overflow = TextOverflow.Ellipsis)
                        }
                    }
                }
            }
        }
    }
}

// ── Persone (compleanni e promemoria: non nel design, restano) ───────────────

@Composable
fun PeopleCard(birthdays: Section<List<Birthday>>, reminders: Section<List<Reminder>>) {
    val c = BrainTheme.colors
    BrainCard(onClick = { openSection(AppSection.CONTATTI) }) {
        BrainCardHeader(stringResource(TodayRes.string.card_people), Icons.Rounded.Cake) { Chevron() }
        Spacer(Modifier.height(10.dp))
        Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
            birthdays.error?.let { SectionFailure(it) }
            birthdays.value.orEmpty().forEach { b ->
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                    Box(Modifier.size(6.dp).background(c.lilac, CircleShape))
                    Text(b.name ?: b.firstName ?: "?", style = BrainType.bodySmall, color = c.t1, modifier = Modifier.weight(1f))
                    b.age?.let { MonoMeta(stringResource(TodayRes.string.card_age_years, it)) }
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
                    MonoMeta(ItFormat.relativeDay(r.nextExpectedDate))
                }
            }
        }
    }
}

// ── Patrimonio ──────────────────────────────────────────────────────────────

@Composable
fun FinanceSnapshotCard(e: Extra<Finance>) {
    if (e.hidden) return
    val c = BrainTheme.colors
    BrainCard(onClick = { openSection(AppSection.FINANZA) }) {
        BrainCardHeader(stringResource(TodayRes.string.card_net_worth), Icons.Rounded.AccountBalanceWallet) { Chevron() }
        Spacer(Modifier.height(14.dp))
        ExtraBody(e) { f ->
            val ch = f.change30d
            val up = (ch?.delta ?: 0.0) >= 0
            val trend = if (up) c.aqua else c.rose
            Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.Bottom, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text(Money.eur(f.total), style = BrainType.bigNumber, color = c.t1, maxLines = 1)
                    if (ch != null) Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                        Icon(if (up) Icons.AutoMirrored.Rounded.TrendingUp else Icons.AutoMirrored.Rounded.TrendingDown, null, tint = trend, modifier = Modifier.size(15.dp))
                        Text(
                            Money.signed(ch.delta) + (ch.pct?.let { " · ${Money.pct(it)}" } ?: "") + " · " + stringResource(TodayRes.string.card_30_days),
                            style = BrainType.label.copy(fontSize = 12.sp), color = trend, maxLines = 1,
                        )
                    } else f.asOf?.let { Text(stringResource(TodayRes.string.card_as_of, ItFormat.relativeDay(it)), style = BrainType.meta, color = c.t3) }
                }
                if (f.history.size >= 2) BrainSparkline(f.history.map { it.value }, trend)
            }
        }
    }
}

// ── Salute ──────────────────────────────────────────────────────────────────

/** The three rings of Oggi: recovery (aqua), sleep (lilac), strain (amber), theme-aware. */
@Composable
fun HealthSnapshotCard(e: Extra<Health>) {
    if (e.hidden) return
    val c = BrainTheme.colors
    BrainCard(onClick = { openSection(AppSection.SALUTE) }) {
        BrainCardHeader(stringResource(R.string.section_health), Icons.Rounded.Favorite) { Chevron() }
        Spacer(Modifier.height(10.dp))
        ExtraBody(e) { h ->
            if (h.latest.isEmpty()) Empty(stringResource(TodayRes.string.card_health_empty))
            else Row(Modifier.fillMaxWidth()) {
                listOf(Triple("recovery", stringResource(TodayRes.string.card_recovery), 100.0 to c.aqua), Triple("sleep", stringResource(TodayRes.string.card_sleep), 100.0 to c.lilac), Triple("strain", stringResource(TodayRes.string.card_strain), 21.0 to c.amber))
                    .forEach { (key, label, scale) ->
                        val s = h.latest[key] ?: return@forEach
                        Column(Modifier.weight(1f), horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(4.dp)) {
                            BrainRing(((s.value ?: 0.0) / scale.first).toFloat(), scale.second) {
                                Text(fmt1(s.value) + if (scale.first == 100.0) "%" else "", style = BrainType.cardTitle.copy(fontSize = 15.sp, letterSpacing = (-0.3).sp), color = c.t1)
                            }
                            Text(label, style = BrainType.label.copy(fontSize = 12.sp), color = c.t2)
                        }
                    }
            }
        }
    }
}

// ── Diario ──────────────────────────────────────────────────────────────────

@Composable
fun JournalCard(section: Section<JournalEntry>) {
    val c = BrainTheme.colors
    val j = section.value
    BrainCard(onClick = { openSection(AppSection.DIARIO) }) {
        BrainCardHeader(stringResource(R.string.section_journal), Icons.AutoMirrored.Rounded.MenuBook) {
            j?.let { MonoMeta(ItFormat.relativeDay(it.metadata?.date).uppercase()) }
        }
        Spacer(Modifier.height(10.dp))
        when {
            section.error != null -> SectionFailure(section.error!!)
            j == null -> Empty(stringResource(TodayRes.string.card_journal_empty))
            else -> {
                Text(
                    j.metadata?.analysis?.summary ?: j.memory,
                    style = BrainType.bodySmall.copy(fontSize = 14.5.sp, lineHeight = 22.5.sp), color = c.t1,
                    maxLines = 6, overflow = TextOverflow.Ellipsis,
                )
                j.metadata?.analysis?.mood?.let {
                    Spacer(Modifier.height(8.dp))
                    Text(it, style = BrainType.meta, color = c.t3)
                }
            }
        }
    }
}

// ── Posizione (non nel design, resta) ───────────────────────────────────────

@Composable
fun LocationCard(e: Extra<CurrentLocation>) {
    if (e.hidden || (e.value != null && e.value?.found != true)) return
    val c = BrainTheme.colors
    BrainCard(onClick = { openSection(AppSection.MAPPA) }) {
        BrainCardHeader(stringResource(TodayRes.string.card_location), Icons.Rounded.MyLocation) { Chevron() }
        Spacer(Modifier.height(10.dp))
        ExtraBody(e) { l ->
            Text(
                l.place?.takeIf { it.isNotBlank() } ?: "%.4f, %.4f".format(Locale.ROOT, l.lat ?: 0.0, l.lon ?: 0.0),
                style = BrainType.bodySmall, color = c.t1, maxLines = 2, overflow = TextOverflow.Ellipsis,
            )
            l.ageHuman?.let { Text(stringResource(TodayRes.string.card_updated, it), style = BrainType.meta, color = c.t3) }
        }
    }
}
