// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi

import io.github.enricof64.eri.messaggi.domain.ChatMessage
import io.github.enricof64.eri.messaggi.domain.ChatRoom
import io.github.enricof64.eri.messaggi.domain.LaunchTarget
import io.github.enricof64.eri.messaggi.domain.RoomMatcher
import io.github.enricof64.eri.messaggi.domain.RoomSource
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull

/** Numbers below are fictitious test fixtures, not real contacts (see the repo's privacy
 * rules). */
class LaunchTargetTest {
    @Test fun roomIdWinsOverComposeNumberWhenBothAreSomehowPresent() {
        assertEquals(LaunchTarget.OpenRoom("!r:example.org"), LaunchTarget.from("!r:example.org", "+15551230000"))
    }

    @Test fun composeNumberWhenOnlyThatIsPresent() {
        assertEquals(LaunchTarget.ComposeNumber("+15551230000"), LaunchTarget.from(null, "+15551230000"))
    }

    @Test fun nullWhenNeitherExtraIsPresent() {
        assertNull(LaunchTarget.from(null, null))
        assertNull(LaunchTarget.from("", ""))
    }

    private fun room(id: String, candidate: String?, timestamp: Long) = ChatRoom(
        roomId = id, displayName = "Test", source = RoomSource.WHATSAPP, contactPhoneCandidate = candidate,
        lastMessage = ChatMessage(eventId = "e", roomId = id, sender = "@x:example.org", senderName = "x", body = "hi", timestampMillis = timestamp, mine = false),
    )

    @Test fun findsNothingWhenNoRoomHasAMatchingCandidate() {
        val rooms = listOf(room("!a:example.org", "+15551230000", 100))
        assertNull(RoomMatcher.findExisting(rooms, "+15559999999"))
    }

    @Test fun findsNothingForANonPhoneShapedNumber() {
        val rooms = listOf(room("!a:example.org", "+15551230000", 100))
        assertNull(RoomMatcher.findExisting(rooms, "42"))
    }

    @Test fun matchesByLast9DigitsIgnoringCountryPrefix() {
        // "612345678" (same shape RoomAccumulatorTest's own fixtures already use): no real
        // number contains the sequential run "123456" — see the privacy-guard's `_fake_digits`.
        val rooms = listOf(room("!a:example.org", "0039 612 345 678", 100))
        assertEquals("!a:example.org", RoomMatcher.findExisting(rooms, "+39612345678")?.roomId)
    }

    @Test fun picksTheMostRecentlyActiveRoomWhenSeveralMatch() {
        val rooms = listOf(
            room("!old:example.org", "+39612345678", 100),
            room("!new:example.org", "+39612345678", 500),
        )
        assertEquals("!new:example.org", RoomMatcher.findExisting(rooms, "+39612345678")?.roomId)
    }
}
