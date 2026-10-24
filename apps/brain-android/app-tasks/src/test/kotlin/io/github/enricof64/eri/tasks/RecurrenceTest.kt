package io.github.enricof64.eri.tasks

import io.github.enricof64.eri.tasks.domain.Due
import io.github.enricof64.eri.tasks.domain.Recurrence
import java.time.LocalDate
import java.time.LocalDateTime
import java.time.ZoneId
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull

/** Same cases as the server's test_tasks_ical.py (recur.py): phone and server agree. */
class RecurrenceTest {
    private fun d(y: Int, m: Int, day: Int) = Due.Day(LocalDate.of(y, m, day))
    private fun next(due: Due, rule: String, after: LocalDate? = null) = Recurrence.nextDue(due, rule, after)

    @Test fun basic() {
        assertEquals(d(2026, 10, 17), next(d(2026, 10, 16), "FREQ=DAILY"))
        assertEquals(d(2026, 10, 19), next(d(2026, 10, 16), "FREQ=DAILY;INTERVAL=3"))
        assertEquals(d(2026, 2, 28), next(d(2026, 1, 31), "FREQ=MONTHLY"))
        assertEquals(d(2027, 10, 16), next(d(2026, 10, 16), "FREQ=YEARLY"))
        assertEquals(d(2025, 2, 28), next(d(2024, 2, 29), "FREQ=YEARLY"))
    }

    @Test fun weeklyByDay() {
        assertEquals(d(2026, 10, 20), next(d(2026, 10, 16), "FREQ=WEEKLY;BYDAY=TU,FR"))
        assertEquals(d(2026, 10, 23), next(d(2026, 10, 20), "FREQ=WEEKLY;BYDAY=TU,FR"))
        assertEquals(d(2026, 10, 26), next(d(2026, 10, 16), "FREQ=WEEKLY;INTERVAL=2;BYDAY=MO"))
    }

    @Test fun monthlyNthWeekday() {
        assertEquals(d(2026, 11, 10), next(d(2026, 10, 13), "FREQ=MONTHLY;BYDAY=2TU"))
        assertEquals(d(2026, 11, 27), next(d(2026, 10, 30), "FREQ=MONTHLY;BYDAY=-1FR"))
        assertEquals(d(2026, 11, 30), next(d(2026, 10, 31), "FREQ=MONTHLY;BYMONTHDAY=-1"))
    }

    @Test fun keepsWallClockAcrossDst() {
        val zone = ZoneId.of("Europe/Rome")
        val due = Due.At(LocalDateTime.of(2026, 10, 16, 18, 0).atZone(zone))
        val n = next(due, "FREQ=MONTHLY") as Due.At
        assertEquals(LocalDateTime.of(2026, 11, 16, 18, 0), n.at.toLocalDateTime())
        assertEquals("2026-11-16T18:00:00+01:00", n.wire())
    }

    @Test fun skipsThePast() {
        assertEquals(d(2026, 10, 14), next(d(2026, 10, 1), "FREQ=DAILY", after = LocalDate.of(2026, 10, 13)))
    }

    @Test fun seriesEnd() {
        assertNull(next(d(2026, 10, 16), "FREQ=DAILY;COUNT=1"))
        assertNull(next(d(2026, 10, 16), "FREQ=DAILY;UNTIL=20261016T000000Z"))
        assertEquals("FREQ=DAILY;COUNT=2", Recurrence.advance("FREQ=DAILY;COUNT=3"))
        assertEquals("FREQ=DAILY", Recurrence.advance("FREQ=DAILY"))
    }

    @Test fun describe() {
        assertEquals("ogni mese", Recurrence.describe("FREQ=MONTHLY", true))
        assertEquals("every 2 weeks", Recurrence.describe("FREQ=WEEKLY;INTERVAL=2", false))
        assertEquals("ogni lun, gio", Recurrence.describe("FREQ=WEEKLY;BYDAY=MO,TH", true))
    }
}
