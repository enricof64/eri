package io.github.enricof64.eri.ui.sections

import androidx.annotation.StringRes
import io.github.enricof64.eri.R
import io.github.enricof64.eri.shared.model.CalendarEvent
import io.github.enricof64.eri.ui.today.ItFormat
import java.time.DayOfWeek
import java.time.LocalDate
import java.time.format.DateTimeFormatter
import java.time.temporal.TemporalAdjusters
import java.util.Locale

/** The three views of Agenda (redesign v1). */
enum class AgendaView(@StringRes val label: Int) { DAY(R.string.agenda_view_day), WEEK(R.string.agenda_view_week), MONTH(R.string.agenda_view_month) }

/** One timed block of the week grid: where it starts/ends (minutes) and its lane among overlaps. */
data class GridBlock(val event: CalendarEvent, val startMin: Int, val endMin: Int, val lane: Int, val lanes: Int)

/** The pure maths of Agenda: ranges, navigation, month cells, event days, the week grid. Unit-tested. */
object AgendaMath {
    /** The week grid shows 08–22, 40 dp per hour. */
    const val H0 = 8
    const val H1 = 22
    const val MIN_BLOCK_MIN = 30

    // the device locale, read per call: it can change while the app runs
    private val loc: Locale get() = Locale.getDefault()
    private val dayFmt: DateTimeFormatter get() = DateTimeFormatter.ofPattern("EEEE d MMMM", loc) // i18n-ok: date pattern
    private val dm: DateTimeFormatter get() = DateTimeFormatter.ofPattern("d MMM", loc)
    private val monthFmt: DateTimeFormatter get() = DateTimeFormatter.ofPattern("MMMM yyyy", loc) // i18n-ok: date pattern

    fun monday(d: LocalDate): LocalDate = d.with(TemporalAdjusters.previousOrSame(DayOfWeek.MONDAY))

    /** Monday-first month grid: whole weeks covering the month (35 or 42 cells, 28 for a February on Monday). */
    fun monthCells(anchor: LocalDate): List<LocalDate> {
        val first = anchor.withDayOfMonth(1)
        val start = monday(first)
        val end = anchor.withDayOfMonth(anchor.lengthOfMonth()).with(TemporalAdjusters.nextOrSame(DayOfWeek.SUNDAY))
        return generateSequence(start) { d -> d.plusDays(1) }.takeWhile { d -> !d.isAfter(end) }.toList()
    }

    /** The days to load for [view] around [anchor]: [from, to). Day uses its week (the 7-day strip). */
    fun range(view: AgendaView, anchor: LocalDate): Pair<LocalDate, LocalDate> = when (view) {
        AgendaView.DAY, AgendaView.WEEK -> monday(anchor).let { m -> m to m.plusDays(7) }
        AgendaView.MONTH -> monthCells(anchor).let { c -> c.first() to c.last().plusDays(1) }
    }

    /** Prev / next: a day, a week or a month depending on the view. */
    fun shift(view: AgendaView, anchor: LocalDate, dir: Int): LocalDate = when (view) {
        AgendaView.DAY -> anchor.plusDays(dir.toLong())
        AgendaView.WEEK -> anchor.plusWeeks(dir.toLong())
        AgendaView.MONTH -> anchor.plusMonths(dir.toLong())
    }

    fun rangeLabel(view: AgendaView, anchor: LocalDate): String = when (view) {
        AgendaView.DAY -> anchor.format(dayFmt).replaceFirstChar { c -> c.titlecase(loc) }
        AgendaView.WEEK -> monday(anchor).let { m -> "${m.format(dm)} – ${m.plusDays(6).format(dm)}" }
        AgendaView.MONTH -> anchor.format(monthFmt).replaceFirstChar { c -> c.titlecase(loc) }
    }

    fun startDay(e: CalendarEvent): LocalDate? = runCatching { LocalDate.parse(e.start.take(10)) }.getOrNull()

    /** Last day the event touches (all-day ends are exclusive; a timed event ending at 00:00 ends the day before). */
    fun endDay(e: CalendarEvent): LocalDate? {
        val s = startDay(e) ?: return null
        val end = ItFormat.parseDateTime(e.end) ?: return s
        val d = end.toLocalDate()
        val last = if (e.allDay || (end.hour == 0 && end.minute == 0)) d.minusDays(1) else d
        return if (last.isBefore(s)) s else last
    }

    /** Does [e] happen on [day] (multi-day events on every day they cover)? */
    fun occursOn(e: CalendarEvent, day: LocalDate): Boolean {
        val s = startDay(e) ?: return false
        val l = endDay(e) ?: s
        return !day.isBefore(s) && !day.isAfter(l)
    }

    fun eventsOn(events: List<CalendarEvent>, day: LocalDate): List<CalendarEvent> =
        events.filter { occursOn(it, day) }.sortedWith(compareBy({ !it.allDay }, { it.start }))

    /** Minutes since midnight of an ISO time on [day] (clamped to that day). */
    fun minutesOn(iso: String, day: LocalDate, isEnd: Boolean): Int {
        val t = ItFormat.parseDateTime(iso) ?: return if (isEnd) 24 * 60 else 0
        return when {
            t.toLocalDate().isBefore(day) -> 0
            t.toLocalDate().isAfter(day) -> 24 * 60
            else -> t.hour * 60 + t.minute
        }
    }

    /**
     * The timed events of [day] as blocks of the 08–22 grid, side by side when
     * they overlap (greedy lanes per overlapping cluster). Blocks outside the
     * window are clamped to it; all-day events are not here.
     */
    fun gridBlocks(events: List<CalendarEvent>, day: LocalDate): List<GridBlock> {
        val timed = eventsOn(events, day).filter { !it.allDay }.map { e ->
            val s = minutesOn(e.start, day, false).coerceIn(H0 * 60, H1 * 60 - MIN_BLOCK_MIN)
            val raw = minutesOn(e.end, day, true)
            val en = raw.coerceIn(s + MIN_BLOCK_MIN, H1 * 60)
            Triple(e, s, en)
        }.sortedWith(compareBy({ it.second }, { -it.third }))
        val out = ArrayList<GridBlock>()
        var cluster = ArrayList<Triple<CalendarEvent, Int, Int>>()
        var clusterEnd = -1
        fun flush() {
            val laneEnds = ArrayList<Int>()
            val lanesOf = cluster.map { (_, s, en) ->
                val free = laneEnds.indexOfFirst { it <= s }
                if (free >= 0) { laneEnds[free] = en; free } else { laneEnds += en; laneEnds.size - 1 }
            }
            cluster.forEachIndexed { i, (e, s, en) -> out += GridBlock(e, s, en, lanesOf[i], laneEnds.size) }
            cluster = ArrayList()
        }
        timed.forEach { t ->
            if (cluster.isNotEmpty() && t.second >= clusterEnd) flush()
            cluster += t
            clusterEnd = maxOf(clusterEnd, t.third)
        }
        if (cluster.isNotEmpty()) flush()
        return out
    }

    /** y (in hours from H0) of a minute of the day: for the grid and the current-time line. */
    fun hoursFromTop(minute: Int): Float = (minute - H0 * 60) / 60f

    /** «15:30–16:00», or [allDayLabel] for an all-day event. */
    fun timeLabel(e: CalendarEvent, allDayLabel: String): String =
        if (e.allDay) allDayLabel else listOf(ItFormat.time(e.start), ItFormat.time(e.end)).filter { it.isNotBlank() }.joinToString("–")
}
