// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi

import io.github.enricof64.eri.messaggi.domain.ChatCategory
import io.github.enricof64.eri.messaggi.domain.ChatMessage
import io.github.enricof64.eri.messaggi.domain.ChatRoom
import io.github.enricof64.eri.messaggi.domain.RoomSource
import io.github.enricof64.eri.messaggi.ui.CHANNELS_FILTER_ID
import io.github.enricof64.eri.messaggi.ui.filterRooms
import kotlin.test.Test
import kotlin.test.assertEquals

/**
 * [filterRooms] (feature request: "un filtro per i messaggi non letti" — the Lista screen's
 * category + unread-only + search combination). The three conditions are independent — the whole
 * point of keeping the unread toggle a SEPARATE control from the single-select account chips (see
 * [io.github.enricof64.eri.messaggi.ui.ChatListScreen]'s own doc) is that a category and
 * unread-only must be combinable, e.g. "WA IT" + "Non lette" together.
 */
class FilterRoomsTest {
    private val waFirst = ChatCategory("wa-fr", "WA FR", RoomSource.WHATSAPP)
    private val waSecond = ChatCategory("wa-it", "WA IT", RoomSource.WHATSAPP)
    private val smsShared = ChatCategory("sms-rcs", "SMS/RCS", RoomSource.SMS_RCS)

    private fun room(
        id: String,
        name: String,
        category: ChatCategory,
        unread: Int = 0,
        body: String = "hello",
        myPowerLevel: Int = 0,
        sendMessageRequiredLevel: Int = 0,
    ) = ChatRoom(
        roomId = id, displayName = name, source = category.source,
        lastMessage = ChatMessage(
            eventId = "\$$id", roomId = id, sender = "@preview:example.org", senderName = name, body = body,
            timestampMillis = 0L, mine = false, msgtype = "m.text",
        ),
        unreadCount = unread, categories = setOf(category),
        myPowerLevel = myPowerLevel, sendMessageRequiredLevel = sendMessageRequiredLevel,
    )

    private val rooms = listOf(
        room("!1", "Marco Neri", waFirst, unread = 2, body = "Ci vediamo stasera?"),
        room("!2", "Giulia (Palestra)", waFirst, unread = 0, body = "Allenamento rimandato"),
        room("!3", "Alice", waSecond, unread = 1, body = "Grazie!"),
        room("!4", "Bob", waSecond, unread = 0, body = "A domani"),
        room("!5", "Carla", smsShared, unread = 3, body = "Chiamami"),
    )

    // Feature request: "potresti aggiungere dopo i vari servizi... il filtro Canali" — the
    // "Canali" chip's selection value is [CHANNELS_FILTER_ID], which [filterRooms] resolves via
    // [io.github.enricof64.eri.messaggi.ui.isChannelRoom] rather than a per-account category
    // match: a read-only broadcast room (myPowerLevel < sendMessageRequiredLevel), regardless of
    // which account it belongs to.
    private val channelRoom = room("!6", "Canale Notizie", waFirst, unread = 4, body = "Nuovo episodio", myPowerLevel = 0, sendMessageRequiredLevel = 50)
    private val roomsWithChannel = rooms + channelRoom

    @Test fun noFiltersReturnsEveryRoom() {
        assertEquals(rooms.map { it.roomId }, filterRooms(rooms, selectedCategory = null, unreadOnly = false, query = "").map { it.roomId })
    }

    @Test fun categoryAloneNarrowsToThatAccount() {
        val result = filterRooms(rooms, selectedCategory = waFirst.id, unreadOnly = false, query = "")
        assertEquals(listOf("!1", "!2"), result.map { it.roomId })
    }

    @Test fun unreadOnlyAloneKeepsOnlyRoomsWithUnreadCountAboveZero() {
        val result = filterRooms(rooms, selectedCategory = null, unreadOnly = true, query = "")
        assertEquals(listOf("!1", "!3", "!5"), result.map { it.roomId })
    }

    @Test fun categoryAndUnreadOnlyCombineAsAnAndNotAnOr() {
        // The scenario the restyle's own design review called out by name: "WA IT" + "Non lette"
        // must show only unread WA IT chats (Alice), never every WA IT chat nor every unread chat.
        val result = filterRooms(rooms, selectedCategory = waSecond.id, unreadOnly = true, query = "")
        assertEquals(listOf("!3"), result.map { it.roomId })
    }

    @Test fun unreadOnlyAndSearchCombineToo() {
        val result = filterRooms(rooms, selectedCategory = null, unreadOnly = true, query = "grazie")
        assertEquals(listOf("!3"), result.map { it.roomId })
    }

    @Test fun allThreeFiltersCombineTogether() {
        val result = filterRooms(rooms, selectedCategory = waFirst.id, unreadOnly = true, query = "stasera")
        assertEquals(listOf("!1"), result.map { it.roomId })
    }

    @Test fun unreadOnlyWithNoUnreadRoomsLeftIsEmptyNotAFallback() {
        val allRead = rooms.map { it.copy(unreadCount = 0) }
        assertEquals(emptyList(), filterRooms(allRead, selectedCategory = null, unreadOnly = true, query = ""))
    }

    // Feature request ("come su whatsapp... rimettere la chat come da leggere"): "Non lette" must
    // also match a room with ZERO real unread messages but the manual flag set — see
    // [io.github.enricof64.eri.messaggi.domain.ChatRoom.showsAsUnread]'s own doc.
    @Test fun unreadOnlyMatchesAManuallyMarkedUnreadRoomWithZeroRealCount() {
        val manuallyUnread = rooms.map { if (it.roomId == "!2") it.copy(manuallyMarkedUnread = true) else it }
        val result = filterRooms(manuallyUnread, selectedCategory = null, unreadOnly = true, query = "")
        assertEquals(setOf("!1", "!2", "!3", "!5"), result.map { it.roomId }.toSet())
    }

    // Feature request ("se è silenziato vuol dire che non me ne frega niente"): muting only
    // excludes a room from AGGREGATE unread totals (see MessagingAppPresentationTest) — per
    // WhatsApp's own convention, the "Non lette" filter's own RESULTS must still include a
    // muted-but-unread room when the owner explicitly asks for unread chats.
    @Test fun unreadOnlyStillMatchesAMutedUnreadRoom() {
        val muted = rooms.map { if (it.roomId == "!1") it.copy(muted = true) else it }
        val result = filterRooms(muted, selectedCategory = null, unreadOnly = true, query = "")
        assertEquals(setOf("!1", "!3", "!5"), result.map { it.roomId }.toSet())
    }

    // Feature request: "la metto in archivio... non la vedo in tutte, ma va in una sezione
    // archivio" — [showArchived] is a fourth, independent condition (see [filterRooms]'s own doc).

    @Test fun archivedRoomsAreExcludedFromTheNormalListByDefault() {
        val withOneArchived = rooms.map { if (it.roomId == "!1") it.copy(archived = true) else it }
        val result = filterRooms(withOneArchived, selectedCategory = null, unreadOnly = false, query = "")
        assertEquals(listOf("!2", "!3", "!4", "!5"), result.map { it.roomId })
    }

    @Test fun archiveDestinationShowsOnlyArchivedRooms() {
        val withOneArchived = rooms.map { if (it.roomId == "!1") it.copy(archived = true) else it }
        val result = filterRooms(withOneArchived, selectedCategory = null, unreadOnly = false, query = "", showArchived = true)
        assertEquals(listOf("!1"), result.map { it.roomId })
    }

    @Test fun archiveDestinationStillCombinesWithCategoryAndSearch() {
        val archived = rooms.map { it.copy(archived = true) }
        val byCategory = filterRooms(archived, selectedCategory = waFirst.id, unreadOnly = false, query = "", showArchived = true)
        assertEquals(listOf("!1", "!2"), byCategory.map { it.roomId })
        val bySearch = filterRooms(archived, selectedCategory = null, unreadOnly = false, query = "grazie", showArchived = true)
        assertEquals(listOf("!3"), bySearch.map { it.roomId })
    }

    @Test fun defaultListNeverLeaksAnArchivedRoomEvenWhenEveryOtherFilterWouldMatchIt() {
        val archived = rooms.map { it.copy(archived = true) }
        assertEquals(emptyList(), filterRooms(archived, selectedCategory = null, unreadOnly = false, query = ""))
    }

    // Feature request: "Canali" as a direct filter chip (see [channelRoom]'s own doc above).

    @Test fun channelsFilterShowsOnlyChannelRoomsRegardlessOfAccount() {
        // [channelRoom] is in `waFirst`'s account, same as !1/!2 — selecting Canali must still
        // show ONLY it, never the whole waFirst account's chats, and never ignore a channel that
        // happens to belong to a DIFFERENT account than the one currently highlighted elsewhere.
        val result = filterRooms(roomsWithChannel, selectedCategory = CHANNELS_FILTER_ID, unreadOnly = false, query = "")
        assertEquals(listOf("!6"), result.map { it.roomId })
    }

    @Test fun channelsFilterIgnoresTheNormalPerAccountCategoryMatch() {
        // A channel room's OWN category id is `waFirst.id`, not [CHANNELS_FILTER_ID] — if the
        // channel branch in `filterRooms` ever regressed to a plain category-id equality check,
        // this would start failing (empty result) instead of finding it by the power-level signal.
        val result = filterRooms(roomsWithChannel, selectedCategory = CHANNELS_FILTER_ID, unreadOnly = false, query = "")
        assertEquals(1, result.size)
        assertEquals(channelRoom.roomId, result.single().roomId)
    }

    @Test fun channelsFilterCombinesWithUnreadOnly() {
        // Orthogonal-dimensions rule (see [io.github.enricof64.eri.messaggi.ui.ChatListScreen]'s
        // own doc on why "Non lette" is a separate control): "Canali" + "Non lette" together must
        // show only UNREAD channels, same "AND not OR" guarantee already covered above for a
        // normal account chip + "Non lette".
        val allReadChannel = channelRoom.copy(unreadCount = 0)
        val withReadChannel = rooms + allReadChannel
        val result = filterRooms(withReadChannel, selectedCategory = CHANNELS_FILTER_ID, unreadOnly = true, query = "")
        assertEquals(emptyList(), result.map { it.roomId })

        val resultWithUnread = filterRooms(roomsWithChannel, selectedCategory = CHANNELS_FILTER_ID, unreadOnly = true, query = "")
        assertEquals(listOf(channelRoom.roomId), resultWithUnread.map { it.roomId })
    }

    @Test fun channelsFilterCombinesWithSearch() {
        val result = filterRooms(roomsWithChannel, selectedCategory = CHANNELS_FILTER_ID, unreadOnly = false, query = "episodio")
        assertEquals(listOf(channelRoom.roomId), result.map { it.roomId })
        val miss = filterRooms(roomsWithChannel, selectedCategory = CHANNELS_FILTER_ID, unreadOnly = false, query = "stasera")
        assertEquals(emptyList(), miss.map { it.roomId })
    }

    @Test fun channelsFilterHonoursTheManualOverride() {
        // Request B's manual "Sposta in Canali"/"Togli da Canali" override must win here too,
        // same as it already does for [io.github.enricof64.eri.messaggi.ui.groupRooms] — a room
        // manually REMOVED from Canali must drop out of the chip's results even though its
        // power levels alone would still classify it as one.
        val overrides = mapOf(channelRoom.roomId to false)
        val result = filterRooms(roomsWithChannel, selectedCategory = CHANNELS_FILTER_ID, unreadOnly = false, query = "", channelOverrides = overrides)
        assertEquals(emptyList(), result.map { it.roomId })

        // And a room manually ADDED to Canali (power levels alone say no) must show up.
        val manuallyAdded = mapOf("!1" to true)
        val added = filterRooms(roomsWithChannel, selectedCategory = CHANNELS_FILTER_ID, unreadOnly = false, query = "", channelOverrides = manuallyAdded)
        assertEquals(setOf("!1", "!6"), added.map { it.roomId }.toSet())
    }
}
