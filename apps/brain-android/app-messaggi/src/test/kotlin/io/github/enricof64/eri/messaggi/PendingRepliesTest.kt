// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi

import io.github.enricof64.eri.messaggi.domain.ChatCategory
import io.github.enricof64.eri.messaggi.domain.ChatMessage
import io.github.enricof64.eri.messaggi.domain.ChatRoom
import io.github.enricof64.eri.messaggi.domain.RoomSource
import io.github.enricof64.eri.messaggi.ui.HoursAgoBucket
import io.github.enricof64.eri.messaggi.ui.hoursAgoBucket
import io.github.enricof64.eri.messaggi.ui.resolvablePendingReplies
import io.github.enricof64.eri.shared.model.PendingReply
import kotlin.test.Test
import kotlin.test.assertEquals

/**
 * Roadmap item 7 ("who you haven't replied to") pure logic: [resolvablePendingReplies] (the
 * dangling-room-id guard — see its own doc on why `ChatListScreen` must never hand a `room_id`
 * the phone has not synced to `onOpenRoomId`) and [hoursAgoBucket] (the `hours_since` duration
 * formatter — no existing helper in this module covers an elapsed-time-ago reading, see that
 * function's own doc).
 */
class PendingRepliesTest {
    private val category = ChatCategory("wa-1", "WhatsApp", RoomSource.WHATSAPP)

    private fun room(id: String) = ChatRoom(
        roomId = id, displayName = "Room $id", source = RoomSource.WHATSAPP,
        lastMessage = ChatMessage(
            eventId = "\$$id", roomId = id, sender = "@preview:example.org", senderName = "Room $id", body = "hi",
            timestampMillis = 0L, mine = false, msgtype = "m.text",
        ),
        unreadCount = 0, categories = setOf(category),
    )

    private fun reply(roomId: String) = PendingReply(roomId = roomId, contactName = "Marco Neri", hoursSince = 3.0, gloss = "chiedeva della palestra")

    @Test fun keepsOnlyRoomsThePhoneHasSynced() {
        val rooms = listOf(room("!known1"), room("!known2"))
        val entries = listOf(reply("!known1"), reply("!unknown"), reply("!known2"))
        val resolved = resolvablePendingReplies(entries, rooms)
        assertEquals(listOf("!known1", "!known2"), resolved.map { it.roomId })
    }

    @Test fun emptyRoomsResolvesNothing() {
        assertEquals(emptyList(), resolvablePendingReplies(listOf(reply("!any")), emptyList()))
    }

    @Test fun lessThanOneHourBucket() {
        assertEquals(HoursAgoBucket.LessThanAnHour, hoursAgoBucket(0.0))
        assertEquals(HoursAgoBucket.LessThanAnHour, hoursAgoBucket(0.4))
        // A server clock skew producing a negative value must never crash/underflow — clamped to
        // the same bucket as "just now".
        assertEquals(HoursAgoBucket.LessThanAnHour, hoursAgoBucket(-1.0))
    }

    @Test fun hoursBucketRoundsToNearestWholeHour() {
        assertEquals(HoursAgoBucket.Hours(1), hoursAgoBucket(1.0))
        assertEquals(HoursAgoBucket.Hours(3), hoursAgoBucket(3.2))
        assertEquals(HoursAgoBucket.Hours(4), hoursAgoBucket(3.6))
    }

    @Test fun crossingTheDayBoundaryBecomesDays() {
        assertEquals(HoursAgoBucket.Days(1), hoursAgoBucket(24.0))
        assertEquals(HoursAgoBucket.Days(2), hoursAgoBucket(47.0))
        // Never "24 hours" — anything close enough to a full day rounds to days, not hours.
        assertEquals(HoursAgoBucket.Days(1), hoursAgoBucket(23.8))
    }
}
