// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone.domain

import kotlinx.datetime.DateTimeUnit
import kotlinx.datetime.LocalDate
import kotlinx.datetime.plus

/**
 * The heatmap of a person (CRM C2, `GET /v1/pim/people/{id}/heatmap?year=&kind=`, behind the server flag
 * `pim.interactions`): the pure part a contact page draws from. The answer carries counts per day and kind and no text,
 * so nothing here can leak what was said. Weeks start on Monday, days are UTC calendar dates, like the server and the web
 * grid (`eri-brain-dashboard/js/tabs/crm-heat-model.js`, which this mirrors; contract in docs/dev/eri-pim-roadmap.md).
 */
object PersonHeatmap {
    val KINDS = listOf("call", "message", "mail", "meeting", "event", "note", "photo")

    /** Kinds the micro calendar draws as an event dot; every other kind is an interaction dot. */
    val EVENT_KINDS = setOf("meeting", "event")

    /** One row of the answer's `days`. [level] is 0..4, chosen by the server. */
    data class Day(val day: String, val counts: Map<String, Int>, val level: Int)

    /** One day of the year grid; [total] is the sum of the counts, [level] clamped to 0..4. */
    data class Cell(val day: LocalDate, val counts: Map<String, Int>, val total: Int, val level: Int)

    /** The grid: [weeks] are columns of seven slots, Monday first, null outside the year. */
    data class Grid(val year: Int, val weeks: List<List<Cell?>>)

    /** `kind=` value for a selection, in the canonical order; empty means every kind. */
    fun kindQuery(selected: Set<String>): String = KINDS.filter { it in selected }.joinToString(",")

    fun yearGrid(year: Int, days: List<Day>): Grid {
        val byDay = HashMap<LocalDate, Day>()
        for (d in days) {
            val parsed = try { LocalDate.parse(d.day) } catch (_: IllegalArgumentException) { null }
            if (parsed != null) byDay[parsed] = d
        }
        val jan1 = LocalDate(year, 1, 1)
        val dec31 = LocalDate(year, 12, 31)
        // DayOfWeek.ordinal is 0 for Monday in kotlinx-datetime
        var start = jan1.plus(-jan1.dayOfWeek.ordinal, DateTimeUnit.DAY)
        val weeks = ArrayList<List<Cell?>>()
        while (start <= dec31) {
            val col = ArrayList<Cell?>(7)
            for (i in 0 until 7) {
                val d = start.plus(i, DateTimeUnit.DAY)
                if (d.year != year) {
                    col.add(null)
                } else {
                    val row = byDay[d]
                    val counts = row?.counts ?: emptyMap()
                    col.add(Cell(d, counts, counts.values.sum(), (row?.level ?: 0).coerceIn(0, 4)))
                }
            }
            weeks.add(col)
            start = start.plus(7, DateTimeUnit.DAY)
        }
        return Grid(year, weeks)
    }

    /** Where focus goes on an arrow key (columns are weeks): up/down a day, left/right a week; the same day when it would leave the year. */
    fun move(day: LocalDate, dDays: Int, year: Int): LocalDate {
        val next = day.plus(dDays, DateTimeUnit.DAY)
        return if (next.year == year) next else day
    }

    /** Micro-calendar dots of one day from its counts. */
    data class Dots(val event: Boolean, val interaction: Boolean)

    fun dots(counts: Map<String, Int>): Dots {
        val kinds = counts.filterValues { it > 0 }.keys
        return Dots(
            event = kinds.any { it in EVENT_KINDS },
            interaction = kinds.any { it !in EVENT_KINDS },
        )
    }
}
