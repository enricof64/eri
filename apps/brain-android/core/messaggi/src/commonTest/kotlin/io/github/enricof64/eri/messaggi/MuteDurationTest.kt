// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi

import io.github.enricof64.eri.messaggi.domain.MuteDuration
import io.github.enricof64.eri.messaggi.domain.muteExpiryAtMillis
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull

/** [muteExpiryAtMillis] (feature request: "silenzia... per sempre, o per tipo 8 ore, 1 giorno,
 * 1 settimana") — the mute-duration-to-expiry-timestamp arithmetic `MatrixSyncEngine.setMuted`
 * uses to decide what (if anything) to remember in `RoomLocalPrefs`. */
class MuteDurationTest {
    private val now = 1_700_000_000_000L

    @Test fun foreverHasNoExpiryToSchedule() {
        assertNull(muteExpiryAtMillis(MuteDuration.FOREVER, now))
    }

    @Test fun eightHoursIsTwentyEightThousandEightHundredSecondsOut() {
        assertEquals(now + 8 * 60 * 60 * 1000L, muteExpiryAtMillis(MuteDuration.HOURS_8, now))
    }

    @Test fun oneDayIsTwentyFourHoursOut() {
        assertEquals(now + 24 * 60 * 60 * 1000L, muteExpiryAtMillis(MuteDuration.DAY_1, now))
    }

    @Test fun oneWeekIsSevenDaysOut() {
        assertEquals(now + 7 * 24 * 60 * 60 * 1000L, muteExpiryAtMillis(MuteDuration.WEEK_1, now))
    }
}
