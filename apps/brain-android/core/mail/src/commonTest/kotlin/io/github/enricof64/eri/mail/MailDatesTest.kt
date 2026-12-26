// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mail

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull

class MailDatesTest {
    @Test fun parsesTheServersForm() {
        assertEquals(0L, MailDates.epochMs("1970-01-01T00:00:00+00:00"))
        assertEquals(1_764_585_360_000L, MailDates.epochMs("2025-12-01T10:36:00+00:00"))
        assertEquals(MailDates.epochMs("2025-12-01T10:36:00Z"), MailDates.epochMs("2025-12-01T11:36:00+01:00"))
        assertEquals(MailDates.epochMs("2025-12-01T10:36:00Z"), MailDates.epochMs("2025-12-01T10:36:00.250Z"))
        assertEquals(MailDates.epochMs("2025-12-01T00:00:00Z"), MailDates.epochMs("2025-12-01"))
    }

    @Test fun notADateIsNull() {
        assertNull(MailDates.epochMs(null)); assertNull(MailDates.epochMs("")); assertNull(MailDates.epochMs("yesterday")); assertNull(MailDates.epochMs("2025-13-01"))
    }

    @Test fun isoRoundTripsIncludingBeforeTheEpoch() {
        for (ms in listOf(0L, 1_764_585_360_000L, 1_798_000_000_000L, -86_400_000L, 951_782_400_000L)) assertEquals(ms, MailDates.epochMs(MailDates.iso(ms)))
        assertEquals("2025-12-01T10:36:00+00:00", MailDates.iso(1_764_585_360_000L))
    }
}
