// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi

import io.github.enricof64.eri.messaggi.domain.ChatMessage
import io.github.enricof64.eri.messaggi.domain.sms.SmsBridgeHealth
import kotlin.test.Test
import kotlin.test.assertFalse
import kotlin.test.assertTrue

private const val T0 = 1_700_000_000_000L

private fun m(id: String, ts: Long, mine: Boolean = false, fromPhone: Boolean = false, type: String = "m.text") =
    ChatMessage(eventId = id, roomId = "!r:example.org", sender = "@a:example.org", senderName = "A", body = "x", timestampMillis = ts, mine = mine, msgtype = type, fromPhone = fromPhone)

class SmsBridgeHealthTest {
    private val now = T0 + 10 * 60_000

    @Test fun newestIncomingOnlyOnThePhoneAndOldMeansTheBridgeIsNotDelivering() {
        assertTrue(SmsBridgeHealth.conversationLooksStale(listOf(m("a", T0), m("b", T0 + 60_000, fromPhone = true)), now))
    }

    @Test fun aFreshPhoneOnlyMessageIsJustBridgeLatency() {
        assertFalse(SmsBridgeHealth.conversationLooksStale(listOf(m("b", now - 60_000, fromPhone = true)), now))
    }

    @Test fun aBridgeDeliveredNewestIncomingMeansHealthy() {
        assertFalse(SmsBridgeHealth.conversationLooksStale(listOf(m("a", T0 + 1_000, fromPhone = true), m("b", T0 + 2_000)), now))
    }

    @Test fun outgoingAndNoticesDoNotCount() {
        // The newest INCOMING one is bridge-delivered; a later phone-only outgoing row is irrelevant.
        assertFalse(SmsBridgeHealth.conversationLooksStale(listOf(m("a", T0), m("b", T0 + 1_000, mine = true, fromPhone = true)), now))
        assertFalse(SmsBridgeHealth.conversationLooksStale(listOf(m("a", T0), m("n", T0 + 1_000, fromPhone = true, type = "m.notice")), now))
        assertFalse(SmsBridgeHealth.conversationLooksStale(emptyList(), now))
    }

    @Test fun listLevelUsesTheLastMessage() {
        assertTrue(SmsBridgeHealth.lastMessageLooksStale(m("a", T0, fromPhone = true), now))
        assertFalse(SmsBridgeHealth.lastMessageLooksStale(m("a", T0), now))
        assertFalse(SmsBridgeHealth.lastMessageLooksStale(m("a", T0, mine = true, fromPhone = true), now))
        assertFalse(SmsBridgeHealth.lastMessageLooksStale(null, now))
    }
}
