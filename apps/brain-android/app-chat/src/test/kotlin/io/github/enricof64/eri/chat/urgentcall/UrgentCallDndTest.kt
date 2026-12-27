// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.urgentcall

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

class UrgentCallDndTest {
    private fun v(filter: Int, calls: Boolean, senders: Int, bypass: Boolean = false) = UrgentCallDnd.verdict(filter, calls, senders, bypass)

    @Test fun offMeansItRings() {
        assertEquals(DndVerdict.NOT_ACTIVE, v(UrgentCallDnd.FILTER_ALL, false, 0))
    }

    @Test fun priorityModeFollowsTheCallSenders() {
        assertEquals(DndVerdict.RINGS, v(2, true, UrgentCallDnd.SENDERS_ANY))
        assertEquals(DndVerdict.NEEDS_CONTACT, v(2, true, UrgentCallDnd.SENDERS_CONTACTS))
        assertEquals(DndVerdict.NEEDS_STARRED_CONTACT, v(2, true, UrgentCallDnd.SENDERS_STARRED))
    }

    @Test fun noCallsOrTotalSilenceBlocksUnlessTheChannelOverrides() {
        assertEquals(DndVerdict.BLOCKED, v(2, false, 0))
        assertEquals(DndVerdict.BLOCKED, v(3, true, 0))
        assertEquals(DndVerdict.BLOCKED, v(4, true, 0))
        assertEquals(DndVerdict.RINGS, v(2, false, 0, bypass = true))
        assertEquals(DndVerdict.RINGS, v(3, false, 0, bypass = true))
    }

    @Test fun thePersonUriIsAnUnroutableMailtoAddress() {
        assertTrue(UrgentCallDnd.personUri == "mailto:assistant@eri.invalid")
        assertTrue(UrgentCallDnd.CONTACT_EMAIL.endsWith(".invalid"))
    }
}
