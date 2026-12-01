// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.assist

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** SPEC §189.30: ERI Telefono's pill request is taken once, fresh, and only for known profiles. */
class PillRequestTest {
    @Test fun theNextPillTakesThePhoneProfileOnce() {
        assertTrue(PillRequest.offer("phone", "+1 555-0100", now = 1_000))
        assertEquals(PillRequest.Active("phone", "+15550100"), PillRequest.take(now = 2_000))
        assertNull(PillRequest.take(now = 2_100))
    }

    @Test fun staleOrUnknownRequestsAreTheNormalPill() {
        PillRequest.offer("phone", null, now = 0)
        assertNull(PillRequest.take(now = PillRequest.TTL_MS + 1))
        assertFalse(PillRequest.offer("admin", "+15550100", now = 0))
        assertFalse(PillRequest.offer(null, null, now = 0))
        assertNull(PillRequest.take(now = 1))
    }

    @Test fun aNumberKeepsOnlyDialCharacters() {
        PillRequest.offer(" Phone ", "abc", now = 0)
        assertEquals(PillRequest.Active("phone", null), PillRequest.take(now = 1))
    }
}
