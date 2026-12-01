// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.tasks

import io.github.enricof64.eri.tasks.domain.RecurrenceRules
import kotlinx.datetime.LocalDate
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull

/** The same cases as the Android `RecurrenceTest` and the server's test_tasks_ical.py (recur.py): phone, iPhone and server agree. */
class RecurrenceRulesTest {
    private fun d(y: Int, m: Int, day: Int) = LocalDate(y, m, day)
    private fun next(from: LocalDate, rule: String, after: LocalDate? = null) = RecurrenceRules.nextDate(from, rule, after)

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
        assertEquals(d(2026, 10, 23), next(d(2026, 10, 16), "FREQ=WEEKLY"))
    }

    @Test fun monthlyNthWeekday() {
        assertEquals(d(2026, 11, 10), next(d(2026, 10, 13), "FREQ=MONTHLY;BYDAY=2TU"))
        assertEquals(d(2026, 11, 27), next(d(2026, 10, 30), "FREQ=MONTHLY;BYDAY=-1FR"))
        assertEquals(d(2026, 11, 30), next(d(2026, 10, 31), "FREQ=MONTHLY;BYMONTHDAY=-1"))
        assertEquals(d(2026, 12, 15), next(d(2026, 11, 15), "FREQ=MONTHLY;BYMONTHDAY=15"))
    }

    @Test fun skipsThePast() {
        assertEquals(d(2026, 10, 14), next(d(2026, 10, 1), "FREQ=DAILY", after = d(2026, 10, 13)))
    }

    @Test fun seriesEnd() {
        assertNull(next(d(2026, 10, 16), "FREQ=DAILY;COUNT=1"))
        assertNull(next(d(2026, 10, 16), "FREQ=DAILY;UNTIL=20261016T000000Z"))
        assertNull(next(d(2026, 10, 16), "COUNT=3"))
        assertEquals("FREQ=DAILY;COUNT=2", RecurrenceRules.advance("FREQ=DAILY;COUNT=3"))
        assertEquals("FREQ=DAILY", RecurrenceRules.advance("FREQ=DAILY"))
    }

    @Test fun describe() {
        assertEquals("ogni mese", RecurrenceRules.describe("FREQ=MONTHLY", true))
        assertEquals("every 2 weeks", RecurrenceRules.describe("FREQ=WEEKLY;INTERVAL=2", false))
        assertEquals("ogni lun, gio", RecurrenceRules.describe("FREQ=WEEKLY;BYDAY=MO,TH", true))
    }
}
