// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi

import io.github.enricof64.eri.messaggi.domain.ChatCategory
import io.github.enricof64.eri.messaggi.domain.ChatMessage
import io.github.enricof64.eri.messaggi.domain.ChatRoom
import io.github.enricof64.eri.messaggi.domain.RoomSource
import io.github.enricof64.eri.messaggi.ui.CHANNELS_FILTER_ID
import io.github.enricof64.eri.messaggi.ui.pickDefaultRoomId
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull

/**
 * [pickDefaultRoomId] (DESIGN.md §4 "Never 'Seleziona una chat'", restyle stage 5): the Fold chat
 * pane's own default room. The core risk this guards against (see [io.github.enricof64.eri.messaggi.ui.MessaggiApp]'s
 * own doc on `foldDefaultRoomId`): [rooms] itself sorts pinned rooms first
 * ([io.github.enricof64.eri.messaggi.domain.RoomAccumulator.rooms]), which would let a stale
 * pinned chat win over a genuinely more recent one if this just took `rooms.firstOrNull()` — this
 * pane's own rule is "most recent", full stop, same key [io.github.enricof64.eri.messaggi.domain.RoomMatcher.findExisting]
 * already uses for the identical reason.
 */
class FoldDefaultRoomTest {
    private val waCategory = ChatCategory("wa-fr", "+33 6 39 98 xx xx", RoomSource.WHATSAPP)
    private val smsCategory = ChatCategory("sms-rcs", "SMS/RCS", RoomSource.SMS_RCS)

    private fun room(
        id: String,
        category: ChatCategory,
        minutesAgo: Long,
        pinned: Boolean = false,
        myPowerLevel: Int = 0,
        sendMessageRequiredLevel: Int = 0,
    ) = ChatRoom(
        roomId = id, displayName = id, source = category.source,
        lastMessage = ChatMessage(
            eventId = "\$$id", roomId = id, sender = "@preview:example.org", senderName = id, body = "hi",
            timestampMillis = System.currentTimeMillis() - minutesAgo * 60_000, mine = false, msgtype = "m.text",
        ),
        categories = setOf(category), pinned = pinned,
        myPowerLevel = myPowerLevel, sendMessageRequiredLevel = sendMessageRequiredLevel,
    )

    @Test fun picksTheMostRecentRoomRegardlessOfListOrder() {
        val rooms = listOf(
            room("!old", waCategory, minutesAgo = 120),
            room("!recent", waCategory, minutesAgo = 5),
        )
        assertEquals("!recent", pickDefaultRoomId(rooms, selectedCategory = null))
    }

    @Test fun aStalePinnedRoomNeverWinsOverAMoreRecentUnpinnedOne() {
        // [rooms] sorts pinned-first (see this class's own doc) — this function must NOT just
        // take the first element, or a months-old pinned chat would always win here.
        val rooms = listOf(
            room("!pinned-stale", waCategory, minutesAgo = 10_000, pinned = true),
            room("!recent", waCategory, minutesAgo = 5),
        )
        assertEquals("!recent", pickDefaultRoomId(rooms, selectedCategory = null))
    }

    @Test fun respectsTheSelectedCategoryFilter() {
        val rooms = listOf(
            room("!wa", waCategory, minutesAgo = 5),
            room("!sms", smsCategory, minutesAgo = 1),
        )
        assertEquals("!wa", pickDefaultRoomId(rooms, selectedCategory = waCategory.id))
    }

    @Test fun nullWhenNoRoomsAreSyncedYet() {
        assertNull(pickDefaultRoomId(emptyList(), selectedCategory = null))
    }

    @Test fun nullWhenTheSelectedCategoryHasNoRoomsLeft() {
        val rooms = listOf(room("!wa", waCategory, minutesAgo = 5))
        assertNull(pickDefaultRoomId(rooms, selectedCategory = smsCategory.id))
    }

    // Feature request: the Fold rail's own "Canali" item (see [ChatListScreen]'s own doc on
    // [CHANNELS_FILTER_ID]) must pick a default room among channel rooms specifically, not among
    // the (non-existent) rooms of a literal `"__channels__"` category id — the exact regression
    // this test guards against (see [pickDefaultRoomId]'s own updated doc).

    @Test fun channelsSelectionPicksTheMostRecentChannelRoomRegardlessOfAccount() {
        val rooms = listOf(
            room("!chat", waCategory, minutesAgo = 1),
            room("!old-channel", waCategory, minutesAgo = 120, sendMessageRequiredLevel = 50),
            room("!recent-channel", smsCategory, minutesAgo = 10, sendMessageRequiredLevel = 50),
        )
        assertEquals("!recent-channel", pickDefaultRoomId(rooms, selectedCategory = CHANNELS_FILTER_ID))
    }

    @Test fun nullWhenChannelsSelectedAndNoRoomIsAChannel() {
        val rooms = listOf(room("!wa", waCategory, minutesAgo = 5))
        assertNull(pickDefaultRoomId(rooms, selectedCategory = CHANNELS_FILTER_ID))
    }

    @Test fun channelsSelectionHonoursTheManualOverride() {
        val rooms = listOf(room("!manual", waCategory, minutesAgo = 5))
        assertNull(pickDefaultRoomId(rooms, selectedCategory = CHANNELS_FILTER_ID))
        val withOverride = pickDefaultRoomId(rooms, selectedCategory = CHANNELS_FILTER_ID, channelOverrides = mapOf("!manual" to true))
        assertEquals("!manual", withOverride)
    }
}
