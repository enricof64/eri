// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.phone

import io.github.enricof64.eri.phone.domain.Recents
import kotlinx.datetime.TimeZone
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.time.Instant

/** The weekday name comes from the platform (Android: java.time), so this test lives in androidUnitTest. */
class RecentsLocaleTest {
    @Test fun weekdayNameIsLocalized() {
        // 2026-11-09 is a Monday
        val millis = Instant.parse("2026-11-09T10:00:00Z").toEpochMilliseconds()
        assertEquals("lunedì", Recents.weekdayName(millis, TimeZone.UTC, "it"))
        assertEquals("Monday", Recents.weekdayName(millis, TimeZone.UTC, "en"))
    }
}
