// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone

import io.github.enricof64.eri.phone.domain.CallConfirm
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class CallConfirmTest {
    @Test fun offByDefaultMeansImmediate() = assertFalse(CallConfirm.deferred(false))
    @Test fun onDefersTheCall() = assertTrue(CallConfirm.deferred(true))
    @Test fun windowIsTwoSeconds() {
        assertEquals(2_000L, CallConfirm.remainingMs(1_000L, 1_000L))
        assertEquals(500L, CallConfirm.remainingMs(1_000L, 2_500L))
        assertFalse(CallConfirm.due(1_000L, 2_999L))
        assertTrue(CallConfirm.due(1_000L, 3_000L))
        assertEquals(0L, CallConfirm.remainingMs(1_000L, 9_000L))
        assertEquals(2_000L, CallConfirm.remainingMs(5_000L, 1_000L))
    }
}
