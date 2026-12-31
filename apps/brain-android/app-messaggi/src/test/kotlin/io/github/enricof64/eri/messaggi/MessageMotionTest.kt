// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.messaggi

import io.github.enricof64.eri.messaggi.ui.ARRIVAL_WINDOW_MILLIS
import io.github.enricof64.eri.messaggi.ui.isFreshArrival
import kotlin.test.Test
import kotlin.test.assertFalse
import kotlin.test.assertTrue

class MessageMotionTest {
    @Test fun onlyAFreshMessageRisesIn() {
        val now = 1_000_000L
        assertTrue(isFreshArrival(now - 500, now))
        assertTrue(isFreshArrival(now, now))
        assertFalse(isFreshArrival(now - ARRIVAL_WINDOW_MILLIS - 1, now))
        assertFalse(isFreshArrival(now + 60_000, now))
    }
}
