// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.push

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull

/** Shapes below mirror the real Matrix Push Gateway wire format (`format: event_id_only`) — no
 * real room/event ids (those never leave the server, see the repo's privacy rules). A real
 * Matrix event id starts with `$`, but that prefix plays no role in this parser, so the fakes
 * below skip it to keep the raw JSON simple. */
class PushGatewayPayloadTest {
    @Test fun parsesAFullNotification() {
        val json = """{"notification":{"event_id":"evt-example","room_id":"!room-example:example.org","counts":{"unread":3},"prio":"high"}}"""
        val n = PushGatewayPayload.parse(json)
        assertEquals("evt-example", n?.eventId)
        assertEquals("!room-example:example.org", n?.roomId)
    }

    @Test fun dropsABadgeOnlyNotification() {
        // Synapse sends this shape when the unread count changes with no specific event behind
        // it (e.g. read on another client) — nothing worth a "Nuovo messaggio" notification.
        val json = """{"notification":{"counts":{"unread":0},"devices":[]}}"""
        assertNull(PushGatewayPayload.parse(json))
    }

    @Test fun dropsANotificationMissingTheRoomId() {
        val json = """{"notification":{"event_id":"evt-example"}}"""
        assertNull(PushGatewayPayload.parse(json))
    }

    @Test fun dropsUnreadableJson() {
        assertNull(PushGatewayPayload.parse("not json"))
    }

    @Test fun dropsAnEmptyBody() {
        assertNull(PushGatewayPayload.parse(""))
        assertNull(PushGatewayPayload.parse("   "))
    }
}
