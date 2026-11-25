package io.github.enricof64.eri.ui.sections

import io.github.enricof64.eri.ui.AppText
import io.github.enricof64.eri.R
import androidx.compose.ui.res.stringResource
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
import androidx.compose.material.icons.automirrored.rounded.KeyboardArrowLeft
import androidx.compose.material.icons.automirrored.rounded.KeyboardArrowRight
import androidx.compose.material.icons.rounded.CalendarMonth
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.Directions
import androidx.compose.material.icons.rounded.EventBusy
import androidx.compose.material.icons.rounded.Place
import androidx.compose.material.icons.rounded.Search
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.material3.pulltorefresh.PullToRefreshBox
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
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
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewModelScope
import androidx.lifecycle.viewmodel.compose.viewModel
import io.github.enricof64.eri.AppContainer
import io.github.enricof64.eri.container
import io.github.enricof64.eri.shared.model.CalendarEvent
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.components.BrainChip
import io.github.enricof64.eri.ui.components.BrainDashedEmpty
import io.github.enricof64.eri.ui.components.BrainOutlineIconButton
import io.github.enricof64.eri.ui.components.BrainSearchField
import io.github.enricof64.eri.ui.components.BrainSegmented
import io.github.enricof64.eri.ui.theme.BrainColors
import io.github.enricof64.eri.ui.theme.BrainPalette
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import io.github.enricof64.eri.ui.today.CalendarColors
import io.github.enricof64.eri.ui.today.ItFormat
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import java.time.LocalDate
import java.time.LocalTime
import java.time.format.TextStyle
import java.util.Locale
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.brainshell.resources.Res
import io.github.enricof64.eri.brainshell.resources.*
import io.github.enricof64.eri.today.resources.Res as TodayRes
import io.github.enricof64.eri.today.resources.*

data class CalendarUi(
    val view: AgendaView = AgendaView.DAY,
    /** The selected day: Giorno shows it, Settimana/Mese the week/month around it. */
    val day: LocalDate = LocalDate.now(),
    val events: Load<List<CalendarEvent>> = Load.Loading,
    val query: String = "",
    /** Calendars switched off with the filter chips. */
    val hidden: Set<String> = emptySet(),
    val selected: CalendarEvent? = null,
)

class CalendarViewModel(app: AppContainer) : SectionViewModel(app) {
    private val _state = MutableStateFlow(CalendarUi())
    val state: StateFlow<CalendarUi> = _state.asStateFlow()
    private val cache = HashMap<Pair<LocalDate, LocalDate>, List<CalendarEvent>>()
    private var job: Job? = null
    private var frozen = false

    init { load() }
    override fun onProfileChanged() { cache.clear(); _state.value = CalendarUi(); load() }

    fun setView(v: AgendaView) { _state.update { it.copy(view = v) }; load() }
    fun shift(dir: Int) { _state.update { it.copy(day = AgendaMath.shift(it.view, it.day, dir)) }; load() }
    fun goToday() { _state.update { it.copy(day = LocalDate.now()) }; load() }
    /** A day header (Settimana) or a cell (Mese): open that day in Giorno. */
    fun openDay(d: LocalDate) { _state.update { it.copy(day = d, view = AgendaView.DAY) }; load() }
    fun pickDay(d: LocalDate) { _state.update { it.copy(day = d) }; load() }
    fun setQuery(q: String) = _state.update { it.copy(query = q) }
    fun toggleCalendar(c: String) = _state.update { it.copy(hidden = if (c in it.hidden) it.hidden - c else it.hidden + c) }
    fun open(e: CalendarEvent?) = _state.update { it.copy(selected = e) }

    fun reload() { cache.clear(); load() }

    /** Debug design gallery: fixed sample events, no server. */
    internal fun preview(events: List<CalendarEvent>, view: AgendaView) {
        job?.cancel(); frozen = true
        _state.update { it.copy(view = view, events = Load.Ok(events)) }
    }

    private fun load() {
        if (frozen) return
        job?.cancel()
        val s = _state.value
        val key = AgendaMath.range(s.view, s.day)
        cache[key]?.let { c -> _state.update { it.copy(events = Load.Ok(c)) }; return }
        _state.update { st -> st.copy(events = (st.events as? Load.Ok)?.copy(refreshing = true) ?: Load.Loading) }
        job = viewModelScope.launch {
            val r = try {
                val list = repo.api().calendar(key.first.toString(), key.second.toString()).events
                    .sortedWith(compareBy({ it.start.take(10) }, { !it.allDay }, { it.start }))
                cache[key] = list
                Load.Ok(list)
            } catch (e: kotlinx.coroutines.CancellationException) {
                throw e
            } catch (e: Exception) {
                e.toErr(AppText.s(R.string.cal_unavailable))
            }
            _state.update { it.copy(events = r) }
        }
    }
}

/** Colore stabile di un calendario (dal nome), statico: per chi non è in composizione. */
fun calendarColor(name: String?): Color {
    val n = (name ?: "").lowercase()
    return when {
        "birthday" in n || "compleann" in n -> BrainColors.Lilac
        else -> when (CalendarColors.kind(name)) {
            CalendarColors.Kind.FAMILY -> BrainColors.Aqua
            CalendarColors.Kind.WORK -> BrainColors.Lilac
            CalendarColors.Kind.PERSONAL -> BrainColors.Amber
        }
    }
}

/** Theme-aware colour of a calendar (data mapping of DESIGN.md; birthdays lilac). */
fun calendarColor(name: String?, p: BrainPalette): Color =
    if (name.orEmpty().lowercase().let { "birthday" in it || "compleann" in it }) p.lilac else CalendarColors.color(name, p)

/** Event block colour: the calendar colour at 24 % mixed into s1. */
private fun blockColor(c: Color, p: BrainPalette): Color = lerp(p.s1, c, 0.24f)

private val HOUR = 40.dp
private val HOUR_COL = 34.dp

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun CalendarScreen() {
    val app = LocalContext.current.container
    val vm = viewModel { CalendarViewModel(app) }
    val ui by vm.state.collectAsStateWithLifecycle()
    ListDetail(
        hasSelection = ui.selected != null,
        onCloseDetail = { vm.open(null) },
        list = { _ -> AgendaPane(ui, vm) },
        detail = { wide -> ui.selected?.let { EventDetail(it, wide) { vm.open(null) } } },
        emptyDetail = { EmptyHint(Icons.Rounded.CalendarMonth, stringResource(Res.string.cal_tap_event)) },
    )
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun AgendaPane(ui: CalendarUi, vm: CalendarViewModel) {
    val c = BrainTheme.colors
    var searching by rememberSaveable { mutableStateOf(ui.query.isNotEmpty()) }
    val all = (ui.events as? Load.Ok)?.data.orEmpty()
    val cals = all.mapNotNull { it.calendar?.takeIf { n -> n.isNotBlank() } }.distinct().sorted()
    val visible = all.filter { it.calendar == null || it.calendar !in ui.hidden }
    Column(Modifier.fillMaxSize()) {
        // header: title + range, prev / Oggi / next (38 dp outline), search
        Row(Modifier.fillMaxWidth().padding(start = 20.dp, end = 12.dp, top = 22.dp, bottom = 16.dp), verticalAlignment = Alignment.Bottom, horizontalArrangement = Arrangement.spacedBy(4.dp)) {
            Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                Text(stringResource(R.string.section_calendar), style = BrainType.screenTitle, color = c.t1)
                Text(AgendaMath.rangeLabel(ui.view, ui.day), style = BrainType.bodySmall.copy(fontSize = 13.5.sp), color = c.t2, maxLines = 1)
            }
            BrainOutlineIconButton(if (searching) Icons.Rounded.Close else Icons.Rounded.Search, if (searching) stringResource(Res.string.cal_close_search) else stringResource(Res.string.cal_search), {
                searching = !searching; if (!searching) vm.setQuery("")
            })
            BrainOutlineIconButton(Icons.AutoMirrored.Rounded.KeyboardArrowLeft, stringResource(R.string.nav_back), { vm.shift(-1) })
            BrainButton(stringResource(R.string.nav_today), vm::goToday, filled = false, height = 38.dp)
            BrainOutlineIconButton(Icons.AutoMirrored.Rounded.KeyboardArrowRight, stringResource(Res.string.cal_next), { vm.shift(1) })
        }
        if (searching) {
            var text by rememberSaveable { mutableStateOf(ui.query) }
            BrainSearchField(text, { text = it; vm.setQuery(it) }, stringResource(Res.string.cal_filter), Modifier.padding(horizontal = 16.dp, vertical = 4.dp))
        }
        BrainSegmented(AgendaView.entries.map { stringResource(it.label) }, ui.view.ordinal, { vm.setView(AgendaView.entries[it]) }, Modifier.padding(horizontal = 16.dp, vertical = 6.dp))
        if (cals.isNotEmpty()) Row(
            Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()).padding(horizontal = 16.dp, vertical = 6.dp),
            horizontalArrangement = Arrangement.spacedBy(6.dp),
        ) {
            cals.forEach { cal -> BrainChip(cal, cal !in ui.hidden, { vm.toggleCalendar(cal) }, dot = calendarColor(cal, c)) }
        }
        LoadBox(ui.events, onRetry = vm::reload) { _, refreshing ->
            PullToRefreshBox(isRefreshing = refreshing, onRefresh = vm::reload, modifier = Modifier.fillMaxSize()) {
                val q = ui.query.trim().lowercase()
                when {
                    q.isNotEmpty() -> SearchResults(visible.filter { e ->
                        q in e.summary.lowercase() || q in (e.location ?: "").lowercase() || q in (e.description ?: "").lowercase()
                    }, ui.query, vm::open)
                    ui.view == AgendaView.DAY -> DayView(ui.day, visible, vm::pickDay, vm::open)
                    ui.view == AgendaView.WEEK -> WeekView(ui.day, visible, vm::openDay, vm::open)
                    else -> MonthView(ui.day, visible, vm::openDay)
                }
            }
        }
    }
}

// ── Giorno ──────────────────────────────────────────────────────────────────

@Composable
private fun DayView(day: LocalDate, events: List<CalendarEvent>, onPick: (LocalDate) -> Unit, onOpen: (CalendarEvent) -> Unit) {
    val c = BrainTheme.colors
    val today = LocalDate.now()
    val monday = AgendaMath.monday(day)
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(bottom = 28.dp)) {
        // 7-day strip: 66 dp cells, selected = t1 fill, today = outline, dot if it has events
        Row(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 8.dp), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            (0 until 7).forEach { i ->
                val d = monday.plusDays(i.toLong())
                val sel = d == day
                val has = AgendaMath.eventsOn(events, d).isNotEmpty()
                Column(
                    Modifier.weight(1f).height(66.dp).clip(RoundedCornerShape(16.dp))
                        .background(if (sel) c.t1 else Color.Transparent)
                        .border(1.dp, if (!sel && d == today) c.line2 else Color.Transparent, RoundedCornerShape(16.dp))
                        .clickable { onPick(d) }
                        .semantics { contentDescription = AgendaMath.rangeLabel(AgendaView.DAY, d) },
                    horizontalAlignment = Alignment.CenterHorizontally,
                    verticalArrangement = Arrangement.Center,
                ) {
                    Text(d.dayOfWeek.getDisplayName(TextStyle.SHORT, androidx.compose.ui.text.intl.Locale.current.platformLocale).take(3).uppercase(), style = BrainType.overline.copy(fontSize = 10.sp), color = if (sel) c.bg else c.t3)
                    Text("${d.dayOfMonth}", style = BrainType.cardTitle.copy(fontSize = 17.sp), color = if (sel) c.bg else c.t1)
                    Box(Modifier.padding(top = 4.dp).size(4.dp).clip(CircleShape).background(if (!has) Color.Transparent else if (sel) c.bg else c.t2))
                }
            }
        }
        Text(AgendaMath.rangeLabel(AgendaView.DAY, day), style = BrainType.cardTitle.copy(fontSize = 17.sp), color = c.t1, modifier = Modifier.padding(start = 20.dp, end = 20.dp, top = 14.dp, bottom = 8.dp))
        val list = AgendaMath.eventsOn(events, day)
        if (list.isEmpty()) BrainDashedEmpty(Modifier.padding(horizontal = 16.dp, vertical = 8.dp)) {
            Text(stringResource(Res.string.cal_free_day), style = BrainType.bodySmall, color = c.t2)
        } else list.forEach { e -> EventRow(e, onOpen) }
    }
}

/** Event row: time (Mono), 2 dp colour bar, title, calendar name. */
@Composable
private fun EventRow(e: CalendarEvent, onOpen: (CalendarEvent) -> Unit) {
    val c = BrainTheme.colors
    Row(
        Modifier.fillMaxWidth().clickable { onOpen(e) }.padding(horizontal = 20.dp, vertical = 10.dp).height(IntrinsicSize.Min),
        horizontalArrangement = Arrangement.spacedBy(14.dp),
    ) {
        Text(AgendaMath.timeLabel(e, stringResource(TodayRes.string.card_all_day)).replace("–", "\n"), style = BrainType.mono.copy(fontSize = 11.5.sp, lineHeight = 15.5.sp), color = c.t2, modifier = Modifier.width(58.dp))
        Box(Modifier.width(2.dp).fillMaxHeight().clip(RoundedCornerShape(2.dp)).background(calendarColor(e.calendar, c)))
        Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(3.dp)) {
            Text(e.summary.ifBlank { stringResource(TodayRes.string.card_untitled) }, style = BrainType.body.copy(fontWeight = FontWeight.Medium), color = c.t1, maxLines = 2, overflow = TextOverflow.Ellipsis)
            val meta = listOfNotNull(e.calendar?.takeIf { it.isNotBlank() }, e.location?.takeIf { it.isNotBlank() })
            if (meta.isNotEmpty()) Text(meta.joinToString(" · "), style = BrainType.meta, color = c.t3, maxLines = 1, overflow = TextOverflow.Ellipsis)
        }
    }
}

@Composable
private fun SearchResults(events: List<CalendarEvent>, query: String, onOpen: (CalendarEvent) -> Unit) {
    val c = BrainTheme.colors
    if (events.isEmpty()) { EmptyHint(Icons.Rounded.EventBusy, stringResource(Res.string.cal_no_match, query)); return }
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(bottom = 28.dp)) {
        events.groupBy { AgendaMath.startDay(it) }.forEach { (d, list) ->
            Text(d?.let { AgendaMath.rangeLabel(AgendaView.DAY, it) } ?: "—", style = BrainType.overline, color = c.t3, modifier = Modifier.padding(start = 20.dp, top = 14.dp, bottom = 2.dp))
            list.forEach { EventRow(it, onOpen) }
        }
    }
}

// ── Settimana (Outlook-style) ───────────────────────────────────────────────

@Composable
private fun WeekView(day: LocalDate, events: List<CalendarEvent>, onOpenDay: (LocalDate) -> Unit, onOpen: (CalendarEvent) -> Unit) {
    val c = BrainTheme.colors
    val monday = AgendaMath.monday(day)
    val days = (0 until 7).map { monday.plusDays(it.toLong()) }
    val today = LocalDate.now()
    // the current-time line moves once a minute
    var nowMin by remember { mutableLongStateOf(LocalTime.now().toSecondOfDay() / 60L) }
    LaunchedEffect(Unit) { while (true) { delay(60_000); nowMin = LocalTime.now().toSecondOfDay() / 60L } }
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(start = 8.dp, end = 12.dp, bottom = 28.dp)) {
        // day headers (tap = Giorno)
        Row(Modifier.fillMaxWidth()) {
            Spacer(Modifier.width(HOUR_COL))
            days.forEach { d ->
                val isToday = d == today
                Column(Modifier.weight(1f).clip(RoundedCornerShape(10.dp)).clickable { onOpenDay(d) }.padding(vertical = 6.dp), horizontalAlignment = Alignment.CenterHorizontally) {
                    Text(d.dayOfWeek.getDisplayName(TextStyle.NARROW, androidx.compose.ui.text.intl.Locale.current.platformLocale), style = BrainType.overline.copy(fontSize = 10.sp), color = c.t3)
                    Box(Modifier.size(24.dp).clip(CircleShape).background(if (isToday) c.t1 else Color.Transparent), contentAlignment = Alignment.Center) {
                        Text("${d.dayOfMonth}", style = BrainType.label.copy(fontWeight = FontWeight.SemiBold), color = if (isToday) c.bg else c.t1)
                    }
                }
            }
        }
        // all-day row
        val allDay = days.map { d -> AgendaMath.eventsOn(events, d).filter { it.allDay } }
        if (allDay.any { it.isNotEmpty() }) Row(Modifier.fillMaxWidth().padding(vertical = 4.dp)) {
            Text(stringResource(Res.string.cal_all_short), style = BrainType.mono.copy(fontSize = 9.sp), color = c.t3, modifier = Modifier.width(HOUR_COL).padding(top = 3.dp))
            allDay.forEach { list ->
                Column(Modifier.weight(1f).padding(horizontal = 1.dp), verticalArrangement = Arrangement.spacedBy(2.dp)) {
                    list.take(2).forEach { e -> MiniPill(e, onOpen) }
                    if (list.size > 2) Text("+${list.size - 2}", style = BrainType.mono.copy(fontSize = 9.sp), color = c.t3)
                }
            }
        }
        HorizontalDivider(thickness = 1.dp, color = c.line)
        // time grid 08–22
        val hours = AgendaMath.H1 - AgendaMath.H0
        Row(Modifier.fillMaxWidth().height(HOUR * hours)) {
            Column(Modifier.width(HOUR_COL).fillMaxHeight()) {
                (AgendaMath.H0 until AgendaMath.H1).forEach { h ->
                    Text("%02d".format(h), style = BrainType.mono.copy(fontSize = 10.sp), color = c.t3, modifier = Modifier.height(HOUR))
                }
            }
            days.forEach { d ->
                val weekend = d.dayOfWeek.value >= 6
                BoxWithConstraints(Modifier.weight(1f).fillMaxHeight().background(if (weekend) c.s2 else Color.Transparent)) {
                    val colW = maxWidth
                    // hour lines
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
                                    Text(ItFormat.time(b.event.start), style = BrainType.mono.copy(fontSize = 8.5.sp), color = c.t2, maxLines = 1)
                                }
                            }
                        }
                    }
                    // rose current-time line in today's column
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
private fun MonthView(day: LocalDate, events: List<CalendarEvent>, onOpenDay: (LocalDate) -> Unit) {
    val c = BrainTheme.colors
    val cells = AgendaMath.monthCells(day)
    val today = LocalDate.now()
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(start = 12.dp, end = 12.dp, bottom = 28.dp)) {
        Row(Modifier.fillMaxWidth().padding(vertical = 6.dp)) {
            listOf("L", "M", "M", "G", "V", "S", "D").forEach { Text(it, style = BrainType.overline.copy(fontSize = 10.sp), color = c.t3, textAlign = TextAlign.Center, modifier = Modifier.weight(1f)) }
        }
        cells.chunked(7).forEach { week ->
            Row(Modifier.fillMaxWidth().height(IntrinsicSize.Min)) {
                week.forEach { d ->
                    val inMonth = d.month == day.month
                    val list = AgendaMath.eventsOn(events, d)
                    Column(
                        Modifier.weight(1f).fillMaxHeight().heightIn(min = 78.dp).border(0.5.dp, c.line)
                            .clickable { onOpenDay(d) }.alpha(if (inMonth) 1f else 0.35f).padding(3.dp),
                        verticalArrangement = Arrangement.spacedBy(2.dp),
                    ) {
                        Box(Modifier.size(22.dp).clip(CircleShape).background(if (d == today) c.t1 else Color.Transparent), contentAlignment = Alignment.Center) {
                            Text("${d.dayOfMonth}", style = BrainType.label.copy(fontSize = 11.5.sp, fontWeight = FontWeight.SemiBold), color = if (d == today) c.bg else c.t1)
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
private fun EventDetail(e: CalendarEvent, wide: Boolean, onClose: () -> Unit) {
    val ctx = LocalContext.current
    val c = BrainTheme.colors
    Column(Modifier.fillMaxSize()) {
        DetailTopBar(e.summary.ifBlank { stringResource(Res.string.cal_event) }, wide, onBack = onClose)
        Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(horizontal = 20.dp, vertical = Space.sm).widthIn(max = 720.dp)) {
            e.calendar?.let { cal ->
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    Box(Modifier.size(8.dp).clip(CircleShape).background(calendarColor(cal, c)))
                    Text(cal, style = BrainType.meta, color = c.t2)
                }
            }
            Spacer(Modifier.height(Space.md))
            Text(e.summary.ifBlank { stringResource(TodayRes.string.card_untitled) }, style = BrainType.screenTitle.copy(fontSize = 26.sp), color = c.t1)
            Spacer(Modifier.height(Space.sm))
            Text(ItFormat.longDate(e.start) + " · " + AgendaMath.timeLabel(e, stringResource(TodayRes.string.card_all_day)), style = BrainType.mono, color = c.t2)
            e.location?.takeIf { it.isNotBlank() }?.let { loc ->
                Spacer(Modifier.height(Space.lg))
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Icon(Icons.Rounded.Place, null, tint = c.t2)
                    Text(loc, style = BrainType.body, color = c.t1, modifier = Modifier.weight(1f))
                }
                Spacer(Modifier.height(Space.md))
                BrainButton(stringResource(Res.string.cal_open_maps), { openLink(ctx, "geo:0,0?q=" + android.net.Uri.encode(loc)) }, filled = false, icon = Icons.Rounded.Directions)
            }
            e.description?.takeIf { it.isNotBlank() }?.let { d ->
                Spacer(Modifier.height(Space.lg))
                SelectionContainer { Text(d, style = BrainType.bodySmall, color = c.t1) }
            }
            Spacer(Modifier.height(Space.xxl))
        }
    }
}
