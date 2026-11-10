package io.github.enricof64.eri.messaggi

import io.github.enricof64.eri.messaggi.domain.ChatCategory
import io.github.enricof64.eri.messaggi.domain.ChatMessage
import io.github.enricof64.eri.messaggi.domain.ChatRoom
import io.github.enricof64.eri.messaggi.domain.RoomSource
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

    private fun room(id: String, name: String, category: ChatCategory, unread: Int = 0, body: String = "hello") = ChatRoom(
        roomId = id, displayName = name, source = category.source,
        lastMessage = ChatMessage(
            eventId = "\$$id", roomId = id, sender = "@preview:example.org", senderName = name, body = body,
            timestampMillis = 0L, mine = false, msgtype = "m.text",
        ),
        unreadCount = unread, categories = setOf(category),
    )

    private val rooms = listOf(
        room("!1", "Marco Neri", waFirst, unread = 2, body = "Ci vediamo stasera?"),
        room("!2", "Giulia (Palestra)", waFirst, unread = 0, body = "Allenamento rimandato"),
        room("!3", "Alice", waSecond, unread = 1, body = "Grazie!"),
        room("!4", "Bob", waSecond, unread = 0, body = "A domani"),
        room("!5", "Carla", smsShared, unread = 3, body = "Chiamami"),
    )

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
}
