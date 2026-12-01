// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.brainshell.sections

import io.github.enricof64.eri.shared.model.CalendarEvent
import kotlinx.datetime.TimeZone
import kotlinx.datetime.toLocalDateTime
import kotlin.time.Instant

/** The three views of Agenda, as on Android. */
enum class AgendaView { DAY, WEEK, MONTH }

/** One timed block of the week grid: where it starts/ends (minutes) and its lane among overlaps. */
data class GridBlock(val event: CalendarEvent, val startMin: Int, val endMin: Int, val lane: Int, val lanes: Int)

/** A local day (days since 1970-01-01) and the minute of that day. */
data class Moment(val day: Long, val minute: Int)

/**
 * The pure maths of Agenda, the common twin of Android's `AgendaMath` (same ranges, same lanes, same rules; days are
 * epoch-day numbers so there is no `java.time`). Names of days and months are NOT here: the screen takes them from
 * string resources, so they follow the language of the phone.
 */
object AgendaMath {
    /** The week grid shows 08–22. */
    const val H0 = 8
    const val H1 = 22
    const val MIN_BLOCK_MIN = 30

    /** 0 = Monday … 6 = Sunday (1970-01-01 was a Thursday). */
    fun weekday(day: Long): Int = ((day + 3) % 7 + 7).toInt() % 7

    fun monday(day: Long): Long = day - weekday(day)

    fun ymd(day: Long): Triple<Int, Int, Int> =
        SectionDates.parts(SectionDates.fromEpochDay(day)).let { Triple(it!!.year, it.month, it.day) }

    fun dayOf(y: Int, m: Int, d: Int): Long = SectionDates.epochDay(SectionDates.iso(y, m, d))!!

    fun iso(day: Long): String = SectionDates.fromEpochDay(day)

    /** Monday-first month grid: whole weeks covering the month (35 or 42 cells, 28 for a February on Monday). */
    fun monthCells(anchor: Long): List<Long> {
        val (y, m, _) = ymd(anchor)
        val first = dayOf(y, m, 1)
        val last = dayOf(y, m, SectionDates.daysInMonth(y, m))
        val start = monday(first)
        val end = last + (6 - weekday(last))
        return (start..end).toList()
    }

    /** The days to load for [view] around [anchor]: [from, to). Day uses its week (the 7-day strip). */
    fun range(view: AgendaView, anchor: Long): Pair<Long, Long> = when (view) {
        AgendaView.DAY, AgendaView.WEEK -> monday(anchor).let { it to it + 7 }
        AgendaView.MONTH -> monthCells(anchor).let { it.first() to it.last() + 1 }
    }

    /** Prev / next: a day, a week or a month depending on the view (a month keeps the day, clamped). */
    fun shift(view: AgendaView, anchor: Long, dir: Int): Long = when (view) {
        AgendaView.DAY -> anchor + dir
        AgendaView.WEEK -> anchor + 7L * dir
        AgendaView.MONTH -> SectionDates.plusMonths(iso(anchor), dir)?.let { SectionDates.epochDay(it) } ?: anchor
    }

    /**
     * An ISO date or date-time as the local day and minute. With a UTC offset ("…+01:00", "…Z") the instant is put in
     * the phone's zone (as Android does); without one the text is already local. A date alone is midnight.
     */
    fun moment(iso: String, zone: () -> TimeZone = { TimeZone.currentSystemDefault() }): Moment? {
        val s = iso.trim()
        if (s.length < 10) return null
        val hasTime = s.length >= 16 && (s[10] == 'T' || s[10] == ' ')
        if (hasTime && (s.endsWith("Z") || Regex("[+-]\\d\\d:?\\d\\d$").containsMatchIn(s.substring(11)))) {
            runCatching {
                val ldt = Instant.parse(s.replace(' ', 'T')).toLocalDateTime(zone())
                return Moment(SectionDates.epochDay(SectionDates.iso(ldt.year, ldt.month.ordinal + 1, ldt.day))!!, ldt.hour * 60 + ldt.minute)
            }
        }
        val day = SectionDates.epochDay(s.take(10)) ?: return null
        val t = if (hasTime) SectionDates.time(s) else null
        val minute = t?.let { it.take(2).toInt() * 60 + it.drop(3).toInt() } ?: 0
        return Moment(day, minute)
    }

    fun startDay(e: CalendarEvent): Long? = moment(e.start)?.day

    /** Last day the event touches (all-day ends are exclusive; a timed event ending at 00:00 ends the day before). */
    fun endDay(e: CalendarEvent): Long? {
        val s = startDay(e) ?: return null
        val end = moment(e.end) ?: return s
        val last = if (e.allDay || end.minute == 0) end.day - 1 else end.day
        return if (last < s) s else last
    }

    /** Does [e] happen on [day] (multi-day events on every day they cover)? */
    fun occursOn(e: CalendarEvent, day: Long): Boolean {
        val s = startDay(e) ?: return false
        val l = endDay(e) ?: s
        return day in s..l
    }

    fun eventsOn(events: List<CalendarEvent>, day: Long): List<CalendarEvent> =
        events.filter { occursOn(it, day) }.sortedWith(compareBy({ !it.allDay }, { moment(it.start)?.minute ?: 0 }, { it.start }))

    /** Minutes since midnight of an ISO time on [day] (clamped to that day). */
    fun minutesOn(iso: String, day: Long, isEnd: Boolean): Int {
        val t = moment(iso) ?: return if (isEnd) 24 * 60 else 0
        return when {
            t.day < day -> 0
            t.day > day -> 24 * 60
            else -> t.minute
        }
    }

    /**
     * The timed events of [day] as blocks of the 08–22 grid, side by side when they overlap (greedy lanes per
     * overlapping cluster). Blocks outside the window are clamped to it; all-day events are not here.
     */
    fun gridBlocks(events: List<CalendarEvent>, day: Long): List<GridBlock> {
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

    /** The first letter in capitals («ottobre 2026» becomes «Ottobre 2026»): the day and month names come lowercase in some languages. */
    fun capitalized(s: String): String = s.replaceFirstChar { it.titlecase() }

    /** The first and last day (year, month, day) of the week of [anchor], Monday to Sunday: the range line of Settimana. */
    fun weekEnds(anchor: Long): Pair<Triple<Int, Int, Int>, Triple<Int, Int, Int>> = ymd(monday(anchor)) to ymd(monday(anchor) + 6)

    /** «15:30», from an ISO date-time ("" when it has no time). */
    fun time(iso: String): String = moment(iso)?.takeIf { iso.length >= 16 }?.minute?.let { "${(it / 60).toString().padStart(2, '0')}:${(it % 60).toString().padStart(2, '0')}" } ?: ""

    /** The text filter of the search box: summary, location, description. */
    fun matches(e: CalendarEvent, q: String): Boolean {
        val n = q.trim().lowercase()
        return n.isEmpty() || n in e.summary.lowercase() || n in (e.location ?: "").lowercase() || n in (e.description ?: "").lowercase()
    }

    /** Stable colour class of a calendar by its name, as Android's `CalendarColors`. */
    enum class Kind { BIRTHDAY, FAMILY, WORK, PERSONAL }

    fun kind(calendar: String?): Kind {
        val n = calendar.orEmpty().lowercase()
        return when {
            "birthday" in n || "compleann" in n -> Kind.BIRTHDAY
            listOf("family", "famiglia", "famille", "casa").any { it in n } -> Kind.FAMILY
            listOf("work", "lavoro", "travail", "ufficio").any { it in n } -> Kind.WORK
            else -> Kind.PERSONAL
        }
    }
}
