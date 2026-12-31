// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.brainshell.sections

import io.github.enricof64.eri.ui.theme.Radii
import io.github.enricof64.eri.ui.theme.BrainFontSize
import androidx.compose.animation.AnimatedContent
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.togetherWith
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.IntrinsicSize
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.automirrored.rounded.KeyboardArrowLeft
import androidx.compose.material.icons.automirrored.rounded.KeyboardArrowRight
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.Directions
import androidx.compose.material.icons.rounded.EventBusy
import androidx.compose.material.icons.rounded.Place
import androidx.compose.material.icons.rounded.CalendarMonth
import androidx.compose.material.icons.rounded.Search
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.VerticalDivider
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.lerp
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.LocalUriHandler
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.github.enricof64.eri.brainshell.resources.*
import io.github.enricof64.eri.shared.model.CalendarEvent
import io.github.enricof64.eri.today.resources.card_all_day
import io.github.enricof64.eri.today.resources.Res as TodayRes
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.components.BrainChip
import io.github.enricof64.eri.ui.components.BrainDashedEmpty
import io.github.enricof64.eri.ui.components.BrainOutlineIconButton
import io.github.enricof64.eri.ui.components.BrainSearchField
import io.github.enricof64.eri.ui.components.BrainSegmented
import io.github.enricof64.eri.ui.theme.BrainPalette
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import kotlinx.coroutines.delay
import kotlinx.datetime.TimeZone
import kotlinx.datetime.toLocalDateTime
import org.jetbrains.compose.resources.stringArrayResource
import org.jetbrains.compose.resources.stringResource

/** Colour of a calendar by its name (the data mapping of DESIGN.md; birthdays lilac): Android's `calendarColor`. */
fun calendarColor(name: String?, p: BrainPalette): Color = when (AgendaMath.kind(name)) {
    AgendaMath.Kind.BIRTHDAY -> p.lilac
    AgendaMath.Kind.FAMILY -> p.family
    AgendaMath.Kind.WORK -> p.work
    AgendaMath.Kind.PERSONAL -> p.personal
}

/** Event block colour: the calendar colour at 24 % mixed into s1. */
private fun blockColor(c: Color, p: BrainPalette): Color = lerp(p.s1, c, 0.24f)

private val HOUR = 40.dp
private val HOUR_COL = 34.dp

/** The localized names Agenda needs, read once per composition. */
internal class Names(val weekdaysLong: List<String>, val weekdaysShort: List<String>, val narrow: List<String>, val monthsLong: List<String>, val monthsShort: List<String>)

@Composable
internal fun rememberNames() = Names(
    stringArrayResource(Res.array.ag_weekdays_long), stringArrayResource(Res.array.sec_weekdays_short), stringArrayResource(Res.array.ag_weekdays_narrow),
    stringArrayResource(Res.array.ag_months_long), stringArrayResource(Res.array.sec_months_short),
)

/** «Monday 16 November» / «Lunedì 16 novembre» (as Android's `EEEE d MMMM`, first letter in capitals). */
@Composable
internal fun dayLabel(day: Long, n: Names): String {
    val (_, m, d) = AgendaMath.ymd(day)
    return AgendaMath.capitalized(stringResource(Res.string.ag_day_long, n.weekdaysLong[AgendaMath.weekday(day)], d, n.monthsLong[m - 1]))
}

@Composable
private fun rangeLabel(view: AgendaView, anchor: Long, n: Names): String = when (view) {
    AgendaView.DAY -> dayLabel(anchor, n)
    AgendaView.WEEK -> {
        val (a, b) = AgendaMath.weekEnds(anchor)
        stringResource(Res.string.ag_week_range, a.third, n.monthsShort[a.second - 1], b.third, n.monthsShort[b.second - 1])
    }
    AgendaView.MONTH -> AgendaMath.ymd(anchor).let { AgendaMath.capitalized(stringResource(Res.string.ag_month_year, n.monthsLong[it.second - 1], it.first)) }
}

@Composable
private fun timeLabel(e: CalendarEvent): String =
    if (e.allDay) stringResource(TodayRes.string.card_all_day)
    else listOf(AgendaMath.time(e.start), AgendaMath.time(e.end)).filter { it.isNotBlank() }.joinToString("–")

/** The phone's minute of the day (for the current-time line of the week grid). */
internal fun currentMinute(): Int = kotlin.time.Clock.System.now().toLocalDateTime(TimeZone.currentSystemDefault()).let { it.hour * 60 + it.minute }

/**
 * What the app around [AgendaScreen] decides. Every default is what iOS has always had; Android's ERI Brain sets the rest
 * (SPEC 550).
 */
class AgendaHost(
    /** Space above and below the title row: the shell of iOS draws its own bar, Android's starts at the screen edge. */
    val headerTop: Dp = 4.dp,
    val headerBottom: Dp = 12.dp,
    /** Width from which the list and the open event sit side by side (a tablet, a foldable); null = never. */
    val splitAt: Dp? = null,
    /** Opens [place] in a maps app; null = Apple Maps through the URI handler. */
    val openMap: ((place: String) -> Unit)? = null,
    /** The system back gesture closes the open event: `back(enabled) { close }`, called while the screen is composed. */
    val back: @Composable (enabled: Boolean, onBack: () -> Unit) -> Unit = { _, _ -> },
)

/** Agenda: Giorno / Settimana / Mese, search, calendar chips, and the event detail, on one screen for Android and iOS. */
@Composable
fun AgendaScreen(controller: AgendaController, now: () -> Int = ::currentMinute, host: AgendaHost = AgendaHost()) {
    val ui by controller.state.collectAsState()
    LaunchedEffect(controller) { controller.start() }
    val close = { controller.open(null) }
    val list: @Composable (Boolean) -> Unit = { _ -> AgendaPane(ui, controller, now, host) }
    val detail: @Composable (Boolean) -> Unit = { wide -> ui.selected?.let { EventDetail(it, wide, host, close) } }
    val split = host.splitAt
    if (split == null) Stacked(ui.selected != null, host, close, list, detail)
    else BoxWithConstraints(Modifier.fillMaxSize()) {
        if (maxWidth >= split) {
            Row(Modifier.fillMaxSize()) {
                Box(Modifier.weight(0.4f).fillMaxHeight()) { list(true) }
                VerticalDivider(color = MaterialTheme.colorScheme.outlineVariant)
                Surface(color = MaterialTheme.colorScheme.surfaceContainerLowest, modifier = Modifier.weight(0.6f).fillMaxHeight()) {
                    if (ui.selected != null) detail(true) else AgendaHint(Icons.Rounded.CalendarMonth, stringResource(Res.string.ag_tap_event))
                }
            }
        } else Stacked(ui.selected != null, host, close, list, detail)
    }
}

/** One at a time: the list, or the open event over it with the system back gesture to return. */
@Composable
private fun Stacked(open: Boolean, host: AgendaHost, close: () -> Unit, list: @Composable (Boolean) -> Unit, detail: @Composable (Boolean) -> Unit) {
    host.back(open, close)
    AnimatedContent(open, transitionSpec = { fadeIn() togetherWith fadeOut() }, label = "agenda") { sel ->
        if (sel) detail(false) else list(false)
    }
}

@Composable
private fun AgendaPane(ui: AgendaUi, vm: AgendaController, now: () -> Int, host: AgendaHost) {
    val c = BrainTheme.colors
    val n = rememberNames()
    var searching by rememberSaveable { mutableStateOf(ui.query.isNotEmpty()) }
    val all = (ui.events as? Load.Loaded)?.value.orEmpty()
    val cals = all.mapNotNull { it.calendar?.takeIf { x -> x.isNotBlank() } }.distinct().sorted()
    val visible = all.filter { it.calendar == null || it.calendar !in ui.hidden }
    val dayList = AgendaLayout.useDayList(androidx.compose.ui.platform.LocalDensity.current.fontScale)
    Column(Modifier.fillMaxSize()) {
        Row(Modifier.fillMaxWidth().padding(start = 20.dp, end = 12.dp, top = host.headerTop, bottom = host.headerBottom), verticalAlignment = Alignment.Bottom, horizontalArrangement = Arrangement.spacedBy(4.dp)) {
            Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                Text(stringResource(Res.string.sec_agenda_title), style = BrainType.screenTitle, color = c.t1)
                Text(rangeLabel(ui.view, ui.day, n), style = BrainType.bodySmall.copy(fontSize = BrainFontSize.s13_5), color = c.t2, maxLines = 1)
            }
            BrainOutlineIconButton(
                if (searching) Icons.Rounded.Close else Icons.Rounded.Search,
                stringResource(if (searching) Res.string.ag_search_close else Res.string.ag_search),
                { searching = !searching; if (!searching) vm.setQuery("") },
            )
            BrainOutlineIconButton(Icons.AutoMirrored.Rounded.KeyboardArrowLeft, stringResource(Res.string.ag_prev), { vm.shift(-1) })
            BrainButton(stringResource(Res.string.ag_today), vm::goToday, filled = false, height = 38.dp)
            BrainOutlineIconButton(Icons.AutoMirrored.Rounded.KeyboardArrowRight, stringResource(Res.string.ag_next), { vm.shift(1) })
        }
        if (searching) {
            var text by rememberSaveable { mutableStateOf(ui.query) }
            BrainSearchField(text, { text = it; vm.setQuery(it) }, stringResource(Res.string.ag_filter_hint), Modifier.padding(horizontal = 16.dp, vertical = 4.dp))
        }
        BrainSegmented(stringArrayResource(Res.array.ag_views), ui.view.ordinal, { vm.setView(AgendaView.entries[it]) }, Modifier.padding(horizontal = 16.dp, vertical = 6.dp))
        if (cals.isNotEmpty()) Row(
            Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()).padding(horizontal = 16.dp, vertical = 6.dp),
            horizontalArrangement = Arrangement.spacedBy(6.dp),
        ) {
            cals.forEach { cal -> BrainChip(cal, cal !in ui.hidden, { vm.toggleCalendar(cal) }, dot = calendarColor(cal, c)) }
        }
        Box(Modifier.weight(1f)) {
            LoadBox(ui.events, vm::reload) { _ ->
                val q = ui.query.trim()
                when {
                    q.isNotEmpty() -> SearchResults(visible.filter { AgendaMath.matches(it, q) }, q, n, vm::open)
                    ui.view == AgendaView.DAY -> DayView(ui.day, vm.today(), visible, n, vm::pickDay, vm::open)
                    // at a large font the grids cannot hold 11 sp text: show the day list instead of shrinking it
                    dayList && ui.view != AgendaView.DAY -> DayView(ui.day, vm.today(), visible, n, vm::pickDay, vm::open)
                    ui.view == AgendaView.WEEK -> WeekView(ui.day, vm.today(), visible, n, now, vm::openDay, vm::open)
                    else -> MonthView(ui.day, vm.today(), visible, n, vm::openDay)
                }
            }
        }
    }
}

/** Type floor and the large-font fallback of the week and month grids. */
object AgendaLayout {
    /** No text in the agenda grids is smaller than this (sp). */
    const val FLOOR_SP = 11f
    /** Above this font scale the grids give way to the day list. */
    const val DAY_LIST_FROM_SCALE = 1.3f
    fun useDayList(fontScale: Float): Boolean = fontScale > DAY_LIST_FROM_SCALE
}

// ── Giorno ──────────────────────────────────────────────────────────────────

@Composable
private fun DayView(day: Long, today: Long, events: List<CalendarEvent>, n: Names, onPick: (Long) -> Unit, onOpen: (CalendarEvent) -> Unit) {
    val c = BrainTheme.colors
    val monday = AgendaMath.monday(day)
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(bottom = 28.dp)) {
        // 7-day strip: selected = t1 fill, today = outline, a dot when the day has events
        Row(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 8.dp), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            (0 until 7).forEach { i ->
                val d = monday + i
                val sel = d == day
                val has = AgendaMath.eventsOn(events, d).isNotEmpty()
                val label = dayLabel(d, n)
                Column(
                    Modifier.weight(1f).height(66.dp).clip(RoundedCornerShape(Radii.field))
                        .background(if (sel) c.t1 else Color.Transparent)
                        .border(1.dp, if (!sel && d == today) c.line2 else Color.Transparent, RoundedCornerShape(Radii.field))
                        .clickable { onPick(d) }
                        .semantics { contentDescription = label },
                    horizontalAlignment = Alignment.CenterHorizontally,
                    verticalArrangement = Arrangement.Center,
                ) {
                    Text(n.weekdaysShort[i].take(3).uppercase(), style = BrainType.overline.copy(fontSize = AgendaLayout.FLOOR_SP.sp), color = if (sel) c.bg else c.t3)
                    Text("${AgendaMath.ymd(d).third}", style = BrainType.cardTitle.copy(fontSize = BrainFontSize.s17), color = if (sel) c.bg else c.t1)
                    Box(Modifier.padding(top = 4.dp).size(4.dp).clip(CircleShape).background(if (!has) Color.Transparent else if (sel) c.bg else c.t2))
                }
            }
        }
        Text(dayLabel(day, n), style = BrainType.cardTitle.copy(fontSize = BrainFontSize.s17), color = c.t1, modifier = Modifier.padding(start = 20.dp, end = 20.dp, top = 14.dp, bottom = 8.dp))
        val list = AgendaMath.eventsOn(events, day)
        if (list.isEmpty()) BrainDashedEmpty(Modifier.padding(horizontal = 16.dp, vertical = 8.dp)) {
            Text(stringResource(Res.string.ag_free_day), style = BrainType.bodySmall, color = c.t2)
        } else list.forEach { e -> EventRow(e, onOpen) }
    }
}

/** Event row: time (mono), 2 dp colour bar, title, calendar name. */
@Composable
private fun EventRow(e: CalendarEvent, onOpen: (CalendarEvent) -> Unit) {
    val c = BrainTheme.colors
    Row(
        Modifier.fillMaxWidth().clickable { onOpen(e) }.padding(horizontal = 20.dp, vertical = 10.dp).height(IntrinsicSize.Min),
        horizontalArrangement = Arrangement.spacedBy(14.dp),
    ) {
        Text(timeLabel(e).replace("–", "\n"), style = BrainType.mono.copy(fontSize = BrainFontSize.s11_5, lineHeight = 15.5.sp), color = c.t2, modifier = Modifier.width(58.dp))
        Box(Modifier.width(2.dp).fillMaxHeight().clip(RoundedCornerShape(Radii.bar)).background(calendarColor(e.calendar, c)))
        Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(3.dp)) {
            Text(e.summary.ifBlank { stringResource(Res.string.sec_untitled) }, style = BrainType.body.copy(fontWeight = FontWeight.Medium), color = c.t1, maxLines = 2, overflow = TextOverflow.Ellipsis)
            val meta = listOfNotNull(e.calendar?.takeIf { it.isNotBlank() }, e.location?.takeIf { it.isNotBlank() })
            if (meta.isNotEmpty()) Text(meta.joinToString(" · "), style = BrainType.meta, color = c.t3, maxLines = 1, overflow = TextOverflow.Ellipsis)
        }
    }
}

@Composable
private fun SearchResults(events: List<CalendarEvent>, query: String, n: Names, onOpen: (CalendarEvent) -> Unit) {
    val c = BrainTheme.colors
    if (events.isEmpty()) { AgendaHint(Icons.Rounded.EventBusy, stringResource(Res.string.ag_no_match, query)); return }
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(bottom = 28.dp)) {
        events.groupBy { AgendaMath.startDay(it) }.forEach { (d, list) ->
            Text(d?.let { dayLabel(it, n) } ?: "—", style = BrainType.overline, color = c.t3, modifier = Modifier.padding(start = 20.dp, top = 14.dp, bottom = 2.dp))
            list.forEach { EventRow(it, onOpen) }
        }
    }
}

// ── Settimana (Outlook-style) ───────────────────────────────────────────────

@Composable
private fun WeekView(day: Long, today: Long, events: List<CalendarEvent>, n: Names, nowMinute: () -> Int, onOpenDay: (Long) -> Unit, onOpen: (CalendarEvent) -> Unit) {
    val c = BrainTheme.colors
    val monday = AgendaMath.monday(day)
    val days = (0 until 7).map { monday + it }
    // the current-time line moves once a minute
    var nowMin by remember { mutableLongStateOf(nowMinute().toLong()) }
    LaunchedEffect(Unit) { while (true) { delay(60_000); nowMin = nowMinute().toLong() } }
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(start = 8.dp, end = 12.dp, bottom = 28.dp)) {
        Row(Modifier.fillMaxWidth()) {
            Spacer(Modifier.width(HOUR_COL))
            days.forEachIndexed { i, d ->
                val isToday = d == today
                Column(Modifier.weight(1f).clip(RoundedCornerShape(Radii.chip)).clickable { onOpenDay(d) }.padding(vertical = 6.dp), horizontalAlignment = Alignment.CenterHorizontally) {
                    Text(n.narrow[i], style = BrainType.overline.copy(fontSize = AgendaLayout.FLOOR_SP.sp), color = c.t3)
                    Box(Modifier.size(24.dp).clip(CircleShape).background(if (isToday) c.t1 else Color.Transparent), contentAlignment = Alignment.Center) {
                        Text("${AgendaMath.ymd(d).third}", style = BrainType.label.copy(fontWeight = FontWeight.SemiBold), color = if (isToday) c.bg else c.t1)
                    }
                }
            }
        }
        val allDay = days.map { d -> AgendaMath.eventsOn(events, d).filter { it.allDay } }
        if (allDay.any { it.isNotEmpty() }) Row(Modifier.fillMaxWidth().padding(vertical = 4.dp)) {
            Text(stringResource(Res.string.ag_all_day_short), style = BrainType.mono.copy(fontSize = AgendaLayout.FLOOR_SP.sp), color = c.t3, modifier = Modifier.width(HOUR_COL).padding(top = 3.dp))
            allDay.forEach { list ->
                Column(Modifier.weight(1f).padding(horizontal = 1.dp), verticalArrangement = Arrangement.spacedBy(2.dp)) {
                    list.take(2).forEach { e -> MiniPill(e, onOpen) }
                    if (list.size > 2) Text("+${list.size - 2}", style = BrainType.mono.copy(fontSize = AgendaLayout.FLOOR_SP.sp), color = c.t3)
                }
            }
        }
        HorizontalDivider(thickness = 1.dp, color = c.line)
        val hours = AgendaMath.H1 - AgendaMath.H0
        Row(Modifier.fillMaxWidth().height(HOUR * hours)) {
            Column(Modifier.width(HOUR_COL).fillMaxHeight()) {
                (AgendaMath.H0 until AgendaMath.H1).forEach { h ->
                    Text(h.toString().padStart(2, '0'), style = BrainType.mono.copy(fontSize = AgendaLayout.FLOOR_SP.sp), color = c.t3, modifier = Modifier.height(HOUR))
                }
            }
            days.forEach { d ->
                val weekend = AgendaMath.weekday(d) >= 5
                BoxWithConstraints(Modifier.weight(1f).fillMaxHeight().background(if (weekend) c.s2 else Color.Transparent)) {
                    val colW = maxWidth
                    (0 until hours).forEach { i -> HorizontalDivider(Modifier.offset(y = HOUR * i), thickness = 1.dp, color = c.line) }
                    AgendaMath.gridBlocks(events, d).forEach { b ->
                        val top = HOUR * AgendaMath.hoursFromTop(b.startMin)
                        val h = HOUR * ((b.endMin - b.startMin) / 60f)
                        val w = colW / b.lanes
                        val col = calendarColor(b.event.calendar, c)
                        Column(
                            Modifier.offset(x = w * b.lane, y = top).width(w).height(h).padding(1.dp)
                                .clip(RoundedCornerShape(Radii.micro)).background(blockColor(col, c))
                                .clickable { onOpen(b.event) },
                        ) {
                            Row(Modifier.fillMaxSize()) {
                                Box(Modifier.width(2.dp).fillMaxHeight().background(col))
                                Column(Modifier.padding(horizontal = 3.dp, vertical = 2.dp)) {
                                    Text(b.event.summary.ifBlank { "—" }, style = BrainType.label.copy(fontSize = AgendaLayout.FLOOR_SP.sp, lineHeight = 13.sp, fontWeight = FontWeight.SemiBold), color = c.t1, maxLines = 3, overflow = TextOverflow.Ellipsis)
                                    Text(AgendaMath.time(b.event.start), style = BrainType.mono.copy(fontSize = AgendaLayout.FLOOR_SP.sp), color = c.t2, maxLines = 1)
                                }
                            }
                        }
                    }
                    if (d == today && nowMin in (AgendaMath.H0 * 60L) until (AgendaMath.H1 * 60L)) {
                        Box(Modifier.offset(y = HOUR * AgendaMath.hoursFromTop(nowMin.toInt())).fillMaxWidth().height(2.dp).background(c.rose))
                    }
                }
            }
        }
    }
}

@Composable
private fun MiniPill(e: CalendarEvent, onOpen: ((CalendarEvent) -> Unit)?) {
    val c = BrainTheme.colors
    val col = calendarColor(e.calendar, c)
    Text(
        e.summary.ifBlank { "—" }, style = BrainType.label.copy(fontSize = AgendaLayout.FLOOR_SP.sp, lineHeight = 14.sp), color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis,
        modifier = Modifier.fillMaxWidth().clip(RoundedCornerShape(Radii.micro)).background(blockColor(col, c))
            .then(if (onOpen != null) Modifier.clickable { onOpen(e) } else Modifier)
            .padding(horizontal = 4.dp, vertical = 1.dp),
    )
}

// ── Mese ────────────────────────────────────────────────────────────────────

@Composable
private fun MonthView(day: Long, today: Long, events: List<CalendarEvent>, n: Names, onOpenDay: (Long) -> Unit) {
    val c = BrainTheme.colors
    val cells = AgendaMath.monthCells(day)
    val month = AgendaMath.ymd(day).second
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(start = 12.dp, end = 12.dp, bottom = 28.dp)) {
        Row(Modifier.fillMaxWidth().padding(vertical = 6.dp)) {
            n.narrow.forEach { Text(it, style = BrainType.overline.copy(fontSize = AgendaLayout.FLOOR_SP.sp), color = c.t3, textAlign = TextAlign.Center, modifier = Modifier.weight(1f)) }
        }
        cells.chunked(7).forEach { week ->
            Row(Modifier.fillMaxWidth().height(IntrinsicSize.Min)) {
                week.forEach { d ->
                    val inMonth = AgendaMath.ymd(d).second == month
                    val list = AgendaMath.eventsOn(events, d)
                    Column(
                        Modifier.weight(1f).fillMaxHeight().heightIn(min = 78.dp).border(0.5.dp, c.line)
                            .clickable { onOpenDay(d) }.alpha(if (inMonth) 1f else 0.35f).padding(3.dp),
                        verticalArrangement = Arrangement.spacedBy(2.dp),
                    ) {
                        Box(Modifier.size(22.dp).clip(CircleShape).background(if (d == today) c.t1 else Color.Transparent), contentAlignment = Alignment.Center) {
                            Text("${AgendaMath.ymd(d).third}", style = BrainType.label.copy(fontSize = BrainFontSize.s11_5, fontWeight = FontWeight.SemiBold), color = if (d == today) c.bg else c.t1)
                        }
                        list.take(2).forEach { MiniPill(it, null) }
                        if (list.size > 2) Text("+${list.size - 2}", style = BrainType.mono.copy(fontSize = AgendaLayout.FLOOR_SP.sp), color = c.t3)
                    }
                }
            }
        }
    }
}

// ── Dettaglio ───────────────────────────────────────────────────────────────

/** A centred icon in a rounded tile and a line under it: «no match», «tap an event». */
@Composable
private fun AgendaHint(icon: ImageVector, text: String) {
    val c = BrainTheme.colors
    Column(Modifier.fillMaxSize().padding(Space.xl), horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.Center) {
        Box(Modifier.size(52.dp).clip(RoundedCornerShape(Radii.row)).background(c.s2), contentAlignment = Alignment.Center) {
            Icon(icon, null, tint = c.t2)
        }
        Spacer(Modifier.height(Space.md))
        Text(text, style = BrainType.bodySmall, color = c.t2, textAlign = TextAlign.Center)
    }
}

@Composable
private fun EventDetail(e: CalendarEvent, wide: Boolean, host: AgendaHost, onClose: () -> Unit) {
    val c = BrainTheme.colors
    val uri = LocalUriHandler.current
    val n = rememberNames()
    Column(Modifier.fillMaxSize()) {
        Row(Modifier.fillMaxWidth().height(52.dp).padding(horizontal = 10.dp), verticalAlignment = Alignment.CenterVertically) {
            IconButton(onClick = onClose) {
                Icon(if (wide) Icons.Rounded.Close else Icons.AutoMirrored.Rounded.ArrowBack, stringResource(if (wide) Res.string.ag_close else Res.string.ag_back), tint = c.t1)
            }
            Text(e.summary.ifBlank { stringResource(Res.string.ag_event) }, style = BrainType.cardTitle.copy(fontSize = BrainFontSize.s15), color = c.t1, maxLines = 1, modifier = Modifier.weight(1f))
        }
        Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(horizontal = 20.dp, vertical = Space.sm).widthIn(max = 720.dp)) {
            e.calendar?.takeIf { it.isNotBlank() }?.let { cal ->
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    Box(Modifier.size(8.dp).clip(CircleShape).background(calendarColor(cal, c)))
                    Text(cal, style = BrainType.meta, color = c.t2)
                }
            }
            Spacer(Modifier.height(Space.md))
            Text(e.summary.ifBlank { stringResource(Res.string.sec_untitled) }, style = BrainType.screenTitle.copy(fontSize = BrainFontSize.s26), color = c.t1)
            Spacer(Modifier.height(Space.sm))
            val startDay = AgendaMath.startDay(e)
            Text(listOfNotNull(startDay?.let { dayLabel(it, n) }, timeLabel(e)).joinToString(" · "), style = BrainType.mono, color = c.t2)
            e.location?.takeIf { it.isNotBlank() }?.let { loc ->
                Spacer(Modifier.height(Space.lg))
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Icon(Icons.Rounded.Place, null, tint = c.t2)
                    Text(loc, style = BrainType.body, color = c.t1, modifier = Modifier.weight(1f))
                }
                Spacer(Modifier.height(Space.md))
                BrainButton(stringResource(Res.string.ag_open_maps), { host.openMap?.invoke(loc) ?: runCatching { uri.openUri("https://maps.apple.com/?q=" + urlEncode(loc)) } }, filled = false, icon = Icons.Rounded.Directions)
            }
            e.description?.takeIf { it.isNotBlank() }?.let { d ->
                Spacer(Modifier.height(Space.lg))
                SelectionContainer { Text(d, style = BrainType.bodySmall, color = c.t1) }
            }
            Spacer(Modifier.height(Space.xxl))
        }
    }
}

/** Percent-encoding for a query value (RFC 3986 unreserved kept). */
internal fun urlEncode(s: String): String = buildString {
    s.encodeToByteArray().forEach { b ->
        val ch = b.toInt() and 0xFF
        if ((ch in 'a'.code..'z'.code) || (ch in 'A'.code..'Z'.code) || (ch in '0'.code..'9'.code) || ch == '-'.code || ch == '_'.code || ch == '.'.code || ch == '~'.code) append(ch.toChar())
        else append('%').append("0123456789ABCDEF"[ch shr 4]).append("0123456789ABCDEF"[ch and 15])
    }
}
