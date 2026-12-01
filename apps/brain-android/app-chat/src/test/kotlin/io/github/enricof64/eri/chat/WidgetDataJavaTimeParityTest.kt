// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.widget.GlanceEvent
import io.github.enricof64.eri.chat.widget.TodayWidgetRepository
import io.github.enricof64.eri.shared.model.CalendarEvent
import java.time.Instant
import java.time.LocalDate
import java.time.LocalDateTime
import java.time.OffsetDateTime
import java.time.ZoneId
import java.time.ZonedDateTime
import java.time.format.DateTimeFormatter
import kotlin.test.Test
import kotlin.test.assertEquals

/**
 * `TodayWidgetRepository.eventLine` was written with `java.time` and now runs on kotlinx-datetime (SPEC 524). The
 * `java.time` version stays here, verbatim, as the oracle: both must say the same for every shape of date a calendar
 * can send, in zones with and without a summer-time jump, on the days around the jumps.
 */
class WidgetDataJavaTimeParityTest {
    private val hhmm = DateTimeFormatter.ofPattern("HH:mm")

    private fun oldEventLine(e: CalendarEvent, day: LocalDate, nowMs: Long, zone: ZoneId): GlanceEvent? {
        val title = e.summary.trim().ifEmpty { return null }
        if (e.allDay || isDateOnly(e.start)) {
            val start = parseDate(e.start) ?: return null
            val end = parseDate(e.end)?.minusDays(1)?.takeIf { it >= start } ?: start
            return if (day in start..end) GlanceEvent(title, null, start.atStartOfDay(zone).toInstant().toEpochMilli()) else null
        }
        val start = parseInstant(e.start, zone) ?: return null
        val end = parseInstant(e.end, zone) ?: start
        if (end.toInstant().toEpochMilli() < nowMs) return null
        if (start.toLocalDate() != day && !(start.toLocalDate() < day && end.toLocalDate() >= day)) return null
        val label = if (start.toLocalDate() < day) "00:00" else start.format(hhmm)
        return GlanceEvent(title, label, start.toInstant().toEpochMilli())
    }

    private fun isDateOnly(s: String) = s.length == 10 && s[4] == '-' && s[7] == '-'
    private fun parseDate(s: String): LocalDate? = runCatching { LocalDate.parse(s.take(10)) }.getOrNull()
    private fun parseInstant(s: String, zone: ZoneId): ZonedDateTime? {
        if (s.isBlank()) return null
        runCatching { return OffsetDateTime.parse(s.replace(" ", "T")).atZoneSameInstant(zone) }
        runCatching { return LocalDateTime.parse(s.replace(" ", "T")).atZone(zone) }
        return null
    }

    private val shapes = listOf(
        "2026-10-13T07:30:00Z", "2026-10-13T07:30Z", "2026-10-13T07:30+02:00", "2026-10-13t07:30z", "2026-10-13T07:30-05:30", "2026-10-13T07:30:00.5Z", "2026-10-13T15:30:00+02:00", "2026-10-13 15:30:00+02:00",
        "2026-10-13T15:30:00.250+02:00", "2026-10-13T15:30:00-05:00", "2026-10-13T20:00:00", "2026-10-13 20:00",
        "2026-10-13T20:00:00.123", "2026-10-13T23:59:59", "2026-10-14T00:00:00", "2026-10-12T23:00:00Z",
        "2026-10-13T20:00:00+0200", "2026-10-13T20:00:00+02", "2026-10-13T20:00:00 +02:00", "2026-10-13t20:00:00z",
        "2026-10-13T24:00:00", "2026-10-13T25:00:00", "2026-13-40T00:00:00Z", "2026-10-13T20:00:00+25:00",
        "2026-10-13", "2026-10-14", "2026-10-13Z", "20261013T200000Z", "13/10/2026", "garbage", "", " ",
        "2026-03-29T02:30:00", "2026-03-29T01:30:00Z", "2026-10-25T02:30:00", "2026-10-25T00:30:00Z",
        "2026-03-08T02:30:00", "2026-11-01T01:30:00",
    )
    private val zones = listOf("Europe/Paris", "UTC", "America/New_York", "Asia/Kolkata", "Pacific/Auckland")
    private val days = listOf("2026-10-12", "2026-10-13", "2026-10-14", "2026-03-29", "2026-10-25", "2026-03-08", "2026-11-01")

    @Test fun kotlinxDatetimeSaysWhatJavaTimeSaid() {
        var compared = 0
        val differences = linkedMapOf<String, String>()
        for (zn in zones) {
            val jz = ZoneId.of(zn)
            val kz = kotlinx.datetime.TimeZone.of(zn)
            for (d in days) {
                val jday = LocalDate.parse(d)
                val kday = kotlinx.datetime.LocalDate.parse(d)
                for (now in listOf(
                    jday.atStartOfDay(jz).toInstant().toEpochMilli(),
                    jday.atTime(12, 0).atZone(jz).toInstant().toEpochMilli(),
                    Instant.parse("2026-10-13T10:00:00Z").toEpochMilli(),
                )) {
                    for (s in shapes) for (end in listOf("", s, "2026-10-13T22:00:00", "2026-10-15", "2026-10-14T01:00:00Z")) for (allDay in listOf(false, true)) {
                        val e = CalendarEvent(summary = " Prova ", start = s, end = end, allDay = allDay)
                        val old = oldEventLine(e, jday, now, jz)
                        val new = TodayWidgetRepository.eventLine(e, kday, now, kz)
                        if (old != new) differences.getOrPut("start=[$s] end=[$end] allDay=$allDay") { "day=$d zone=$zn now=$now: java.time $old, kotlinx $new" }
                        compared++
                    }
                }
            }
        }
        assertEquals(true, compared > 20_000, "compared $compared")
        assertEquals("", differences.entries.joinToString("\n") { it.key + " -> " + it.value }.take(6000))
    }
}
