package io.github.enricof64.eri.tasks.domain

import java.time.DayOfWeek
import java.time.LocalDate
import java.time.LocalDateTime
import java.time.OffsetDateTime
import java.time.ZoneId
import java.time.ZonedDateTime
import java.time.format.DateTimeFormatter
import java.time.temporal.ChronoUnit
import java.time.temporal.TemporalAdjusters

/**
 * A due value: a day, or a moment in the phone's zone. The wire form is
 * `YYYY-MM-DD` or ISO with offset (SPEC §36.2).
 */
sealed interface Due {
    val date: LocalDate

    data class Day(override val date: LocalDate) : Due
    data class At(val at: ZonedDateTime) : Due {
        override val date: LocalDate get() = at.toLocalDate()
    }

    fun wire(): String = when (this) {
        is Day -> date.toString()
        is At -> at.toOffsetDateTime().format(WIRE)
    }

    /** When it counts as passed: a day at its end, a time at that moment. */
    fun deadline(zone: ZoneId): ZonedDateTime = when (this) {
        is Day -> date.atTime(23, 59).atZone(zone)
        is At -> at
    }

    companion object {
        val WIRE: DateTimeFormatter = DateTimeFormatter.ofPattern("yyyy-MM-dd'T'HH:mm:ssXXX")

        fun parse(s: String?, zone: ZoneId): Due? {
            if (s.isNullOrBlank()) return null
            return runCatching {
                if (s.length == 10) Day(LocalDate.parse(s))
                else At(runCatching { OffsetDateTime.parse(s).atZoneSameInstant(zone) }
                    .getOrElse { LocalDateTime.parse(s).atZone(zone) })
            }.getOrNull()
        }
    }
}

/**
 * Next occurrence of a recurring task — twin of the server's `recur.py`
 * (same subset of RRULE, same cases in RecurrenceTest / test_tasks_ical.py).
 * Completing a recurring task moves its due date here instead of closing it.
 */
object Recurrence {
    private val DAYS = listOf("MO", "TU", "WE", "TH", "FR", "SA", "SU")

    fun parse(rule: String?): Map<String, String> =
        (rule ?: "").uppercase().removePrefix("RRULE:").split(';').mapNotNull {
            val i = it.indexOf('='); if (i <= 0) null else it.substring(0, i).trim() to it.substring(i + 1).trim()
        }.toMap()

    private fun addMonths(d: LocalDate, months: Long, day: Int? = null): LocalDate {
        val m = d.withDayOfMonth(1).plusMonths(months)
        return m.withDayOfMonth(minOf(day ?: d.dayOfMonth, m.lengthOfMonth()))
    }

    private fun nthWeekday(month: LocalDate, n: Int, wd: DayOfWeek): LocalDate? {
        val days = (1..month.lengthOfMonth()).map { month.withDayOfMonth(it) }.filter { it.dayOfWeek == wd }
        return if (n > 0) days.getOrNull(n - 1) else days.getOrNull(days.size + n)
    }

    private fun step(d: LocalDate, r: Map<String, String>): LocalDate {
        val n = (r["INTERVAL"]?.toIntOrNull() ?: 1).coerceAtLeast(1).toLong()
        val byday = r["BYDAY"].orEmpty().split(',').filter { it.isNotBlank() }
        return when (r["FREQ"]) {
            "WEEKLY" -> {
                val wds = byday.mapNotNull { DAYS.indexOf(it.takeLast(2)).takeIf { i -> i >= 0 } }.distinct().sorted()
                if (wds.isEmpty()) return d.plusWeeks(n)
                val today = d.dayOfWeek.value - 1
                wds.firstOrNull { it > today }?.let { return d.plusDays((it - today).toLong()) }
                d.with(TemporalAdjusters.previousOrSame(DayOfWeek.MONDAY)).plusWeeks(n).plusDays(wds.first().toLong())
            }
            "MONTHLY" -> {
                if (byday.size == 1 && DAYS.indexOf(byday[0].takeLast(2)) >= 0) {
                    val spec = byday[0]
                    val nth = spec.dropLast(2).toIntOrNull() ?: 1
                    val wd = DayOfWeek.of(DAYS.indexOf(spec.takeLast(2)) + 1)
                    for (k in 1..24) {
                        nthWeekday(d.withDayOfMonth(1).plusMonths(n * k), nth, wd)?.let { return it }
                    }
                    return addMonths(d, n)
                }
                val md = r["BYMONTHDAY"]?.takeIf { !it.contains(',') }?.toIntOrNull()
                if (md != null && md < 0) {
                    val m = d.withDayOfMonth(1).plusMonths(n)
                    m.withDayOfMonth(m.lengthOfMonth() + md + 1)
                } else addMonths(d, n, md)
            }
            "YEARLY" -> addMonths(d, 12 * n)
            else -> d.plusDays(n)
        }
    }

    private fun until(r: Map<String, String>): LocalDate? = r["UNTIL"]?.takeIf { it.length >= 8 }?.let {
        runCatching { LocalDate.of(it.substring(0, 4).toInt(), it.substring(4, 6).toInt(), it.substring(6, 8).toInt()) }.getOrNull()
    }

    /** The occurrence after [due] and after [after]; null = the series is over. */
    fun nextDue(due: Due, rule: String, after: LocalDate? = null): Due? {
        val r = parse(rule)
        if (r["FREQ"] == null) return null
        if ((r["COUNT"]?.toIntOrNull() ?: 2) <= 1) return null
        var next = step(due.date, r)
        var guard = 0
        while (after != null && !next.isAfter(after) && guard++ < 1000) next = step(next, r)
        until(r)?.let { if (next.isAfter(it)) return null }
        return when (due) {
            is Due.Day -> Due.Day(next)
            is Due.At -> Due.At(due.at.plusDays(ChronoUnit.DAYS.between(due.date, next)))
        }
    }

    /** The rule of the remaining series (COUNT minus one). */
    fun advance(rule: String): String {
        val r = LinkedHashMap(parse(rule))
        val c = r["COUNT"]?.toIntOrNull() ?: return rule
        r["COUNT"] = maxOf(1, c - 1).toString()
        return (listOf("FREQ") + r.keys.filter { it != "FREQ" }).joinToString(";") { "$it=${r[it]}" }
    }

    /** A short human description, «ogni mese» / «every 2 weeks». */
    fun describe(rule: String?, italian: Boolean): String? {
        val r = parse(rule)
        val freq = r["FREQ"] ?: return null
        val n = r["INTERVAL"]?.toIntOrNull() ?: 1
        val byday = r["BYDAY"].orEmpty()
        val itNames = mapOf("MO" to "lun", "TU" to "mar", "WE" to "mer", "TH" to "gio", "FR" to "ven", "SA" to "sab", "SU" to "dom")
        val enNames = mapOf("MO" to "Mon", "TU" to "Tue", "WE" to "Wed", "TH" to "Thu", "FR" to "Fri", "SA" to "Sat", "SU" to "Sun")
        val days = byday.split(',').filter { it.length >= 2 }.joinToString(", ") { (if (italian) itNames else enNames)[it.takeLast(2)] ?: it }
        val unit = when (freq) {
            "DAILY" -> if (italian) (if (n == 1) "giorno" else "giorni") else (if (n == 1) "day" else "days")
            "WEEKLY" -> if (italian) (if (n == 1) "settimana" else "settimane") else (if (n == 1) "week" else "weeks")
            "MONTHLY" -> if (italian) (if (n == 1) "mese" else "mesi") else (if (n == 1) "month" else "months")
            else -> if (italian) (if (n == 1) "anno" else "anni") else (if (n == 1) "year" else "years")
        }
        val head = if (italian) "ogni " + (if (n > 1) "$n " else "") + unit else "every " + (if (n > 1) "$n " else "") + unit
        return if (days.isNotEmpty() && freq == "WEEKLY") (if (italian) "ogni $days" else "every $days") else head
    }
}
