package io.github.enricof64.eri.brainshell.sections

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
import androidx.compose.material.icons.rounded.Search
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.lerp
import androidx.compose.ui.platform.LocalUriHandler
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.github.enricof64.eri.brainshell.resources.*
import io.github.enricof64.eri.shared.model.CalendarEvent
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

/** «Monday, November 16» / «Lunedì 16 Novembre». */
@Composable
internal fun dayLabel(day: Long, n: Names): String {
    val (_, m, d) = AgendaMath.ymd(day)
    return stringResource(Res.string.ag_day_long, n.weekdaysLong[AgendaMath.weekday(day)], d, n.monthsLong[m - 1])
}

@Composable
private fun rangeLabel(view: AgendaView, anchor: Long, n: Names): String = when (view) {
    AgendaView.DAY -> dayLabel(anchor, n)
    AgendaView.WEEK -> {
        val a = AgendaMath.ymd(AgendaMath.monday(anchor)); val b = AgendaMath.ymd(AgendaMath.monday(anchor) + 6)
        stringResource(Res.string.ag_week_range, a.third, n.monthsShort[a.second - 1], b.third, n.monthsShort[b.second - 1])
    }
    AgendaView.MONTH -> AgendaMath.ymd(anchor).let { stringResource(Res.string.ag_month_year, n.monthsLong[it.second - 1], it.first) }
}

@Composable
private fun timeLabel(e: CalendarEvent): String =
    if (e.allDay) stringResource(Res.string.sec_all_day)
    else listOf(AgendaMath.time(e.start), AgendaMath.time(e.end)).filter { it.isNotBlank() }.joinToString("–")

/** The phone's minute of the day (for the current-time line of the week grid). */
internal fun currentMinute(): Int = kotlin.time.Clock.System.now().toLocalDateTime(TimeZone.currentSystemDefault()).let { it.hour * 60 + it.minute }

/** Agenda as on Android: Giorno / Settimana / Mese, search, calendar chips, and the event detail. */
@Composable
fun AgendaScreen(controller: AgendaController, now: () -> Int = ::currentMinute) {
    val ui by controller.state.collectAsState()
    LaunchedEffect(controller) { controller.start() }
    val sel = ui.selected
    if (sel != null) EventDetail(sel, onClose = { controller.open(null) }) else AgendaPane(ui, controller, now)
}

@Composable
private fun AgendaPane(ui: AgendaUi, vm: AgendaController, now: () -> Int) {
    val c = BrainTheme.colors
    val n = rememberNames()
    var searching by remember { mutableStateOf(ui.query.isNotEmpty()) }
    val all = (ui.events as? Load.Loaded)?.value.orEmpty()
    val cals = all.mapNotNull { it.calendar?.takeIf { x -> x.isNotBlank() } }.distinct().sorted()
    val visible = all.filter { it.calendar == null || it.calendar !in ui.hidden }
    Column(Modifier.fillMaxSize()) {
        Row(Modifier.fillMaxWidth().padding(start = 20.dp, end = 12.dp, top = 4.dp, bottom = 12.dp), verticalAlignment = Alignment.Bottom, horizontalArrangement = Arrangement.spacedBy(4.dp)) {
            Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                Text(stringResource(Res.string.sec_agenda_title), style = BrainType.screenTitle, color = c.t1)
                Text(rangeLabel(ui.view, ui.day, n), style = BrainType.bodySmall.copy(fontSize = 13.5.sp), color = c.t2, maxLines = 1)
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
            var text by remember { mutableStateOf(ui.query) }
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
                    ui.view == AgendaView.WEEK -> WeekView(ui.day, vm.today(), visible, n, now, vm::openDay, vm::open)
                    else -> MonthView(ui.day, vm.today(), visible, n, vm::openDay)
                }
            }
        }
    }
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
                    Modifier.weight(1f).height(66.dp).clip(RoundedCornerShape(16.dp))
                        .background(if (sel) c.t1 else Color.Transparent)
                        .border(1.dp, if (!sel && d == today) c.line2 else Color.Transparent, RoundedCornerShape(16.dp))
                        .clickable { onPick(d) }
                        .semantics { contentDescription = label },
                    horizontalAlignment = Alignment.CenterHorizontally,
                    verticalArrangement = Arrangement.Center,
                ) {
                    Text(n.weekdaysShort[i].take(3).uppercase(), style = BrainType.overline.copy(fontSize = 10.sp), color = if (sel) c.bg else c.t3)
                    Text("${AgendaMath.ymd(d).third}", style = BrainType.cardTitle.copy(fontSize = 17.sp), color = if (sel) c.bg else c.t1)
                    Box(Modifier.padding(top = 4.dp).size(4.dp).clip(CircleShape).background(if (!has) Color.Transparent else if (sel) c.bg else c.t2))
                }
            }
        }
        Text(dayLabel(day, n), style = BrainType.cardTitle.copy(fontSize = 17.sp), color = c.t1, modifier = Modifier.padding(start = 20.dp, end = 20.dp, top = 14.dp, bottom = 8.dp))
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
        Text(timeLabel(e).replace("–", "\n"), style = BrainType.mono.copy(fontSize = 11.5.sp, lineHeight = 15.5.sp), color = c.t2, modifier = Modifier.width(58.dp))
        Box(Modifier.width(2.dp).fillMaxHeight().clip(RoundedCornerShape(2.dp)).background(calendarColor(e.calendar, c)))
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
    if (events.isEmpty()) {
        Column(Modifier.fillMaxSize().padding(32.dp), horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.Center) {
            Icon(Icons.Rounded.EventBusy, null, tint = c.t3, modifier = Modifier.size(36.dp))
            Spacer(Modifier.height(10.dp))
            Text(stringResource(Res.string.ag_no_match, query), style = BrainType.bodySmall, color = c.t2, textAlign = TextAlign.Center)
        }
        return
    }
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
                Column(Modifier.weight(1f).clip(RoundedCornerShape(10.dp)).clickable { onOpenDay(d) }.padding(vertical = 6.dp), horizontalAlignment = Alignment.CenterHorizontally) {
                    Text(n.narrow[i], style = BrainType.overline.copy(fontSize = 10.sp), color = c.t3)
                    Box(Modifier.size(24.dp).clip(CircleShape).background(if (isToday) c.t1 else Color.Transparent), contentAlignment = Alignment.Center) {
                        Text("${AgendaMath.ymd(d).third}", style = BrainType.label.copy(fontWeight = FontWeight.SemiBold), color = if (isToday) c.bg else c.t1)
                    }
                }
            }
        }
        val allDay = days.map { d -> AgendaMath.eventsOn(events, d).filter { it.allDay } }
        if (allDay.any { it.isNotEmpty() }) Row(Modifier.fillMaxWidth().padding(vertical = 4.dp)) {
            Text(stringResource(Res.string.ag_all_day_short), style = BrainType.mono.copy(fontSize = 9.sp), color = c.t3, modifier = Modifier.width(HOUR_COL).padding(top = 3.dp))
            allDay.forEach { list ->
                Column(Modifier.weight(1f).padding(horizontal = 1.dp), verticalArrangement = Arrangement.spacedBy(2.dp)) {
                    list.take(2).forEach { e -> MiniPill(e, onOpen) }
                    if (list.size > 2) Text("+${list.size - 2}", style = BrainType.mono.copy(fontSize = 9.sp), color = c.t3)
                }
            }
        }
        HorizontalDivider(thickness = 1.dp, color = c.line)
        val hours = AgendaMath.H1 - AgendaMath.H0
        Row(Modifier.fillMaxWidth().height(HOUR * hours)) {
            Column(Modifier.width(HOUR_COL).fillMaxHeight()) {
                (AgendaMath.H0 until AgendaMath.H1).forEach { h ->
                    Text(h.toString().padStart(2, '0'), style = BrainType.mono.copy(fontSize = 10.sp), color = c.t3, modifier = Modifier.height(HOUR))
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
                                .clip(RoundedCornerShape(4.dp)).background(blockColor(col, c))
                                .clickable { onOpen(b.event) },
                        ) {
                            Row(Modifier.fillMaxSize()) {
                                Box(Modifier.width(2.dp).fillMaxHeight().background(col))
                                Column(Modifier.padding(horizontal = 3.dp, vertical = 2.dp)) {
                                    Text(b.event.summary.ifBlank { "—" }, style = BrainType.label.copy(fontSize = 9.5.sp, lineHeight = 11.sp, fontWeight = FontWeight.SemiBold), color = c.t1, maxLines = 3, overflow = TextOverflow.Ellipsis)
                                    Text(AgendaMath.time(b.event.start), style = BrainType.mono.copy(fontSize = 8.5.sp), color = c.t2, maxLines = 1)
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
        e.summary.ifBlank { "—" }, style = BrainType.label.copy(fontSize = 9.5.sp, lineHeight = 12.sp), color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis,
        modifier = Modifier.fillMaxWidth().clip(RoundedCornerShape(4.dp)).background(blockColor(col, c))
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
            n.narrow.forEach { Text(it, style = BrainType.overline.copy(fontSize = 10.sp), color = c.t3, textAlign = TextAlign.Center, modifier = Modifier.weight(1f)) }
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
                            Text("${AgendaMath.ymd(d).third}", style = BrainType.label.copy(fontSize = 11.5.sp, fontWeight = FontWeight.SemiBold), color = if (d == today) c.bg else c.t1)
                        }
                        list.take(2).forEach { MiniPill(it, null) }
                        if (list.size > 2) Text("+${list.size - 2}", style = BrainType.mono.copy(fontSize = 9.sp), color = c.t3)
                    }
                }
            }
        }
    }
}

// ── Dettaglio ───────────────────────────────────────────────────────────────

@Composable
private fun EventDetail(e: CalendarEvent, onClose: () -> Unit) {
    val c = BrainTheme.colors
    val uri = LocalUriHandler.current
    val n = rememberNames()
    Column(Modifier.fillMaxSize()) {
        Row(Modifier.fillMaxWidth().height(52.dp).padding(horizontal = 10.dp), verticalAlignment = Alignment.CenterVertically) {
            IconButton(onClick = onClose) { Icon(Icons.AutoMirrored.Rounded.ArrowBack, stringResource(Res.string.ag_back), tint = c.t1) }
            Text(e.summary.ifBlank { stringResource(Res.string.ag_event) }, style = BrainType.cardTitle, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis)
        }
        Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(horizontal = 20.dp, vertical = Space.sm)) {
            e.calendar?.takeIf { it.isNotBlank() }?.let { cal ->
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    Box(Modifier.size(8.dp).clip(CircleShape).background(calendarColor(cal, c)))
                    Text(cal, style = BrainType.meta, color = c.t2)
                }
            }
            Spacer(Modifier.height(Space.md))
            Text(e.summary.ifBlank { stringResource(Res.string.sec_untitled) }, style = BrainType.screenTitle.copy(fontSize = 26.sp), color = c.t1)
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
                BrainButton(stringResource(Res.string.ag_open_maps), { runCatching { uri.openUri("https://maps.apple.com/?q=" + urlEncode(loc)) } }, filled = false, icon = Icons.Rounded.Directions)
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
