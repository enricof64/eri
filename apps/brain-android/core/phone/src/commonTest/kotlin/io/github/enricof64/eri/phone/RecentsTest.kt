package io.github.enricof64.eri.phone

import io.github.enricof64.eri.phone.domain.AfterCall
import io.github.enricof64.eri.phone.domain.RecentCall
import io.github.enricof64.eri.phone.domain.RecentKind
import io.github.enricof64.eri.phone.domain.Recents
import io.github.enricof64.eri.phone.domain.RecordingUpload
import kotlinx.datetime.LocalDate
import kotlinx.datetime.TimeZone
import kotlin.time.Instant
import kotlin.test.Test
import kotlin.test.assertEquals

class RecentsTest {
    private fun call(id: Long, n: String, k: RecentKind, at: Long) = RecentCall(id, n, null, k, at, 30)

    @Test fun consecutiveSameNumberAndKindCollapse() {
        val g = Recents.group(listOf(
            call(1, "+33639980001", RecentKind.MISSED, 300),
            call(2, "06 39 98 00 01", RecentKind.MISSED, 200), // same number, other format
            call(3, "0639980001", RecentKind.INCOMING, 100),
            call(4, "0700000000", RecentKind.MISSED, 50),
        ))
        assertEquals(listOf(2, 1, 1), g.map { it.count })
        assertEquals(1L, g.first().first.id)
    }

    @Test fun dayHeadersAndDuration() {
        val now = 1_700_000_000_000L
        assertEquals(Recents.Day.TODAY, Recents.day(now - 60_000, now, TimeZone.UTC))
        assertEquals(Recents.Day.YESTERDAY, Recents.day(now - 86_400_000, now, TimeZone.UTC))
        // DESIGN.md §3: 2-6 days ago is the weekday name (OGGI, IERI, LUNEDÌ…), not a raw date
        assertEquals(Recents.Day.THIS_WEEK, Recents.day(now - 2 * 86_400_000L, now, TimeZone.UTC))
        assertEquals(Recents.Day.THIS_WEEK, Recents.day(now - 5 * 86_400_000L, now, TimeZone.UTC))
        assertEquals(Recents.Day.OLDER, Recents.day(now - 7 * 86_400_000L, now, TimeZone.UTC))
        assertEquals("1:05", Recents.duration(65))
        assertEquals("1:02:03", Recents.duration(3723))
        assertEquals(1, Recents.missedCount(listOf(call(1, "1", RecentKind.MISSED, 10), call(2, "1", RecentKind.MISSED, 1)), 5))
    }

    @Test fun groupingNeverCrossesMidnight() {
        // same number, same kind, 2 minutes apart but on different calendar days (UTC)
        val day1 = Instant.parse("2026-11-09T23:59:00Z").toEpochMilliseconds()
        val day2 = Instant.parse("2026-11-10T00:01:00Z").toEpochMilliseconds()
        val g = Recents.group(listOf(
            call(2, "0639980001", RecentKind.MISSED, day2),
            call(1, "0639980001", RecentKind.MISSED, day1),
        ), TimeZone.UTC)
        assertEquals(listOf(1, 1), g.map { it.count })
    }

    @Test fun afterCallTexts() {
        assertEquals("Telefonata con Anna del 2026-11-09: richiamare lunedì",
            AfterCall.memoryText("Anna", " richiamare lunedì ", LocalDate(2026, 11, 9)))
        assertEquals("mandare il preventivo", AfterCall.taskTitle("Anna", "\nmandare il preventivo\nentro venerdì"))
        assertEquals("Richiamare Anna", AfterCall.taskTitle("Anna", "  "))
    }

    @Test fun recordingUploadNames() {
        assertEquals("eri-telefono-1700-+33639980001.aac", RecordingUpload.filename("+33 6 39 98 00 01", 1700))
        assertEquals("eri-telefono-5-unknown.aac", RecordingUpload.filename("", 5))
        assertEquals("outgoing", RecordingUpload.direction(true))
    }
}
