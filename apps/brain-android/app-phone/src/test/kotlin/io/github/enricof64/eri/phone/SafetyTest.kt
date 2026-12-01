// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.phone

import io.github.enricof64.eri.phone.domain.Safety
import io.github.enricof64.eri.phone.domain.SimUi
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

/**
 * p2.7 crashed at launch: SDK 37 refused TelecomManager.getPhoneAccount (READ_PHONE_NUMBERS)
 * with a SecurityException that escaped the reload coroutine. Any refused platform read must
 * become «nothing» and be logged, never a crash.
 */
class SafetyTest {
    /** A SIM source as the platform behaves on the Fold without READ_PHONE_NUMBERS. */
    private val refusingSimSource: () -> List<SimUi> = {
        throw SecurityException("Neither user 10123 nor current process has android.permission.READ_PHONE_NUMBERS")
    }

    @Test fun aRefusedSimSourceIsAnEmptyListNotACrash() {
        val logged = mutableListOf<Throwable>()
        val sims = Safety.orElse(emptyList(), { logged += it }, refusingSimSource)
        assertTrue(sims.isEmpty())
        assertEquals(1, logged.size)
        assertTrue(logged.single() is SecurityException)
    }

    @Test fun otherPlatformFailuresDegradeToo() {
        assertEquals(-1, Safety.orElse(-1) { throw IllegalStateException("telephony not ready") })
        assertEquals(7, Safety.orElse(-1) { 7 })
    }
}
