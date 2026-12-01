// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.tasks.domain

import kotlinx.datetime.DateTimeUnit
import kotlinx.datetime.DayOfWeek
import kotlinx.datetime.LocalDate
import kotlinx.datetime.isoDayNumber
import kotlinx.datetime.number
import kotlinx.datetime.plus

/**
 * Next occurrence of a recurring task: the pure date part of the Android app's `Recurrence`, shared with iOS and
 * with it (it delegates here). Twin of the server's `recur.py` (same subset of RRULE, same cases in the tests).
 */
object RecurrenceRules {
    private val DAYS = listOf("MO", "TU", "WE", "TH", "FR", "SA", "SU")

    fun parse(rule: String?): Map<String, String> =
        (rule ?: "").uppercase().removePrefix("RRULE:").split(';').mapNotNull {
            val i = it.indexOf('='); if (i <= 0) null else it.substring(0, i).trim() to it.substring(i + 1).trim()
        }.toMap()

    private fun first(d: LocalDate) = LocalDate(d.year, d.month.number, 1)

    private fun addMonths(d: LocalDate, months: Int, day: Int? = null): LocalDate {
        val m = first(d).plus(months, DateTimeUnit.MONTH)
        return LocalDate(m.year, m.month.number, minOf(day ?: d.day, Dues.daysIn(m)))
    }

    private fun nthWeekday(month: LocalDate, n: Int, wd: DayOfWeek): LocalDate? {
        val days = (1..Dues.daysIn(month)).map { LocalDate(month.year, month.month.number, it) }.filter { it.dayOfWeek == wd }
        return if (n > 0) days.getOrNull(n - 1) else days.getOrNull(days.size + n)
    }

    private fun step(d: LocalDate, r: Map<String, String>): LocalDate {
        val n = (r["INTERVAL"]?.toIntOrNull() ?: 1).coerceAtLeast(1)
        val byday = r["BYDAY"].orEmpty().split(',').filter { it.isNotBlank() }
        return when (r["FREQ"]) {
            "WEEKLY" -> {
                val wds = byday.mapNotNull { DAYS.indexOf(it.takeLast(2)).takeIf { i -> i >= 0 } }.distinct().sorted()
                if (wds.isEmpty()) return d.plus(7 * n, DateTimeUnit.DAY)
                val today = d.dayOfWeek.isoDayNumber - 1
                wds.firstOrNull { it > today }?.let { return d.plus(it - today, DateTimeUnit.DAY) }
                d.plus(-today, DateTimeUnit.DAY).plus(7 * n, DateTimeUnit.DAY).plus(wds.first(), DateTimeUnit.DAY)
            }
            "MONTHLY" -> {
                if (byday.size == 1 && DAYS.indexOf(byday[0].takeLast(2)) >= 0) {
                    val spec = byday[0]
                    val nth = spec.dropLast(2).toIntOrNull() ?: 1
                    val wd = DayOfWeek(DAYS.indexOf(spec.takeLast(2)) + 1)
                    for (k in 1..24) {
                        nthWeekday(first(d).plus(n * k, DateTimeUnit.MONTH), nth, wd)?.let { return it }
                    }
                    return addMonths(d, n)
                }
                val md = r["BYMONTHDAY"]?.takeIf { !it.contains(',') }?.toIntOrNull()
                if (md != null && md < 0) {
                    val m = first(d).plus(n, DateTimeUnit.MONTH)
                    LocalDate(m.year, m.month.number, Dues.daysIn(m) + md + 1)
                } else addMonths(d, n, md)
            }
            "YEARLY" -> addMonths(d, 12 * n)
            else -> d.plus(n, DateTimeUnit.DAY)
        }
    }

    private fun until(r: Map<String, String>): LocalDate? = r["UNTIL"]?.takeIf { it.length >= 8 }?.let {
        runCatching { LocalDate(it.substring(0, 4).toInt(), it.substring(4, 6).toInt(), it.substring(6, 8).toInt()) }.getOrNull()
    }

    /** The occurrence date after [from] and after [after]; null = the series is over. */
    fun nextDate(from: LocalDate, rule: String, after: LocalDate? = null): LocalDate? {
        val r = parse(rule)
        if (r["FREQ"] == null) return null
        if ((r["COUNT"]?.toIntOrNull() ?: 2) <= 1) return null
        var next = step(from, r)
        var guard = 0
        while (after != null && next <= after && guard++ < 1000) next = step(next, r)
        until(r)?.let { if (next > it) return null }
        return next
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
