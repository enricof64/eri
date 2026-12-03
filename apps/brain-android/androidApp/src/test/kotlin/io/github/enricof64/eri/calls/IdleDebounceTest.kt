// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.calls

import kotlin.test.Test
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/** The second PHONE_STATE broadcast of one hang-up must not redo the work; a fresh process (no previous IDLE) must never skip. */
class IdleDebounceTest {
    @Test fun aFreshProcessNeverTreatsItsFirstIdleAsAnEcho() {
        assertFalse(IdleDebounce.isEcho(0L, 1_000_000L))
    }

    @Test fun theSecondBroadcastWithinTheWindowIsAnEchoAndALaterOneIsNot() {
        assertTrue(IdleDebounce.isEcho(1_000L, 1_020L))
        assertTrue(IdleDebounce.isEcho(1_000L, 1_000L + IdleDebounce.WINDOW_MS - 1))
        assertFalse(IdleDebounce.isEcho(1_000L, 1_000L + IdleDebounce.WINDOW_MS))
        assertFalse(IdleDebounce.isEcho(5_000L, 4_000L))      // the clock went back: not an echo
    }
}
