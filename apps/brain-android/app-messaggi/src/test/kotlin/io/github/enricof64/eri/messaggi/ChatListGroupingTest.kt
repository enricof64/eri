// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi

import io.github.enricof64.eri.messaggi.domain.ChatCategory
import io.github.enricof64.eri.messaggi.domain.ChatRoom
import io.github.enricof64.eri.messaggi.domain.RoomSource
import io.github.enricof64.eri.messaggi.ui.groupRooms
import io.github.enricof64.eri.messaggi.ui.isChannelRoom
import io.github.enricof64.eri.messaggi.ui.nextChannelOverride
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull
import kotlin.test.assertTrue

/**
 * [groupRooms] (Fissate/Chat/Canali exclusivity) and [isChannelRoom]/[nextChannelOverride] (the
 * manual "Sposta in Canali" override — feature request B). Placeholder-only data throughout, same
 * convention as [FilterRoomsTest]'s own "Alice"/"Bob"/"Carla"/"Team Cantina".
 */
class ChatListGroupingTest {
    private val category = ChatCategory("wa-1", "WhatsApp", RoomSource.WHATSAPP)

    private fun room(
        id: String,
        name: String,
        pinned: Boolean = false,
        myPowerLevel: Int = 0,
        sendMessageRequiredLevel: Int = 0,
    ) = ChatRoom(
        roomId = id, displayName = name, source = RoomSource.WHATSAPP, pinned = pinned,
        myPowerLevel = myPowerLevel, sendMessageRequiredLevel = sendMessageRequiredLevel,
        categories = setOf(category),
    )

    @Test fun ordinaryRoomsLandInChat() {
        val rooms = listOf(room("!1", "Marco Neri"), room("!2", "Alice"))
        val groups = groupRooms(rooms)
        assertEquals(listOf("!1", "!2"), groups.chat.map { it.roomId })
        assertTrue(groups.pinned.isEmpty())
        assertTrue(groups.channels.isEmpty())
    }

    @Test fun pinnedRoomsLandInFissate() {
        val rooms = listOf(room("!1", "Marco Neri", pinned = true), room("!2", "Alice"))
        val groups = groupRooms(rooms)
        assertEquals(listOf("!1"), groups.pinned.map { it.roomId })
        assertEquals(listOf("!2"), groups.chat.map { it.roomId })
    }

    @Test fun powerLevelChannelsLandInCanali() {
        val channel = room("!1", "Canale Notizie", myPowerLevel = 0, sendMessageRequiredLevel = 50)
        val normal = room("!2", "Alice")
        val groups = groupRooms(listOf(channel, normal))
        assertEquals(listOf("!1"), groups.channels.map { it.roomId })
        assertEquals(listOf("!2"), groups.chat.map { it.roomId })
    }

    // The bug a stub `isChannelRoom() = false` could never surface, and a real signal
    // immediately would have: a room that is BOTH pinned AND a channel must land in exactly
    // ONE group (pinned wins — see [groupRooms]'s own doc), never both (which would hand
    // `LazyColumn` a duplicate item key and crash).
    @Test fun aPinnedChannelLandsOnlyInFissateNeverInCanaliToo() {
        val pinnedChannel = room("!1", "Canale Notizie", pinned = true, myPowerLevel = 0, sendMessageRequiredLevel = 50)
        val groups = groupRooms(listOf(pinnedChannel))
        assertEquals(listOf("!1"), groups.pinned.map { it.roomId })
        assertTrue(groups.channels.isEmpty())
    }

    @Test fun everyRoomLandsInExactlyOneGroup() {
        val rooms = listOf(
            room("!1", "Marco Neri"),
            room("!2", "Alice", pinned = true),
            room("!3", "Canale Notizie", myPowerLevel = 0, sendMessageRequiredLevel = 50),
            room("!4", "Giulia (Palestra)", pinned = true, myPowerLevel = 0, sendMessageRequiredLevel = 50),
        )
        val groups = groupRooms(rooms)
        val everyGroupedId = groups.pinned.map { it.roomId } + groups.chat.map { it.roomId } + groups.channels.map { it.roomId }
        assertEquals(rooms.map { it.roomId }.toSet(), everyGroupedId.toSet())
        assertEquals(rooms.size, everyGroupedId.size) // no room counted twice
    }

    // Request B: the manual override wins outright over the automatic power-level signal.

    @Test fun manualOverrideWinsOverAnOrdinaryRoomsAutomaticSignal() {
        val ordinary = room("!1", "Alice")
        assertTrue(isChannelRoom(ordinary, overrides = mapOf("!1" to true)))
    }

    @Test fun manualOverrideCanAlsoPullAGenuineChannelBackOutOfCanali() {
        val channel = room("!1", "Canale Notizie", myPowerLevel = 0, sendMessageRequiredLevel = 50)
        assertEquals(false, isChannelRoom(channel, overrides = mapOf("!1" to false)))
    }

    @Test fun noOverrideFallsBackToTheAutomaticSignal() {
        val channel = room("!1", "Canale Notizie", myPowerLevel = 0, sendMessageRequiredLevel = 50)
        assertTrue(isChannelRoom(channel, overrides = emptyMap()))
    }

    @Test fun nextOverrideIsTheOppositeOfTheCurrentClassification() {
        val ordinary = room("!1", "Alice")
        // Not currently a channel (no override, automatic signal says no) -> next override moves
        // it INTO Canali.
        assertEquals(true, nextChannelOverride(ordinary, overrides = emptyMap()))
    }

    @Test fun nextOverrideClearsBackToNullWhenItWouldOnlyRestateTheAutomaticSignal() {
        // A genuine channel, manually forced OUT of Canali (override = false) — toggling it again
        // would move it back to exactly what the automatic signal already says (a channel), so the
        // override should clear to `null` rather than persist a redundant `true`.
        val channel = room("!1", "Canale Notizie", myPowerLevel = 0, sendMessageRequiredLevel = 50)
        assertNull(nextChannelOverride(channel, overrides = mapOf("!1" to false)))
    }

    @Test fun nextOverrideStaysNonNullWhenItGenuinelyDiffersFromTheAutomaticSignal() {
        // A genuine channel (auto-detected `true`), with a (redundant) override ALSO `true` —
        // tapping "Togli da Canali" wants it OUT despite the automatic signal still saying "in".
        // That genuinely differs from auto, so it must stay a real `false`, never clear to `null`
        // (which would put it right back in Canali via the automatic signal alone).
        val channel = room("!1", "Canale Notizie", myPowerLevel = 0, sendMessageRequiredLevel = 50)
        assertEquals(false, nextChannelOverride(channel, overrides = mapOf("!1" to true)))
    }
}
