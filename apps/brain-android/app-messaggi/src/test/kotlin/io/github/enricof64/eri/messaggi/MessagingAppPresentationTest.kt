package io.github.enricof64.eri.messaggi

import io.github.enricof64.eri.messaggi.domain.ChatCategory
import io.github.enricof64.eri.messaggi.domain.ChatMessage
import io.github.enricof64.eri.messaggi.domain.ChatRoom
import io.github.enricof64.eri.messaggi.domain.RoomSource
import io.github.enricof64.eri.messaggi.ui.channelUnreadCount
import io.github.enricof64.eri.messaggi.ui.combinedAccountLabel
import io.github.enricof64.eri.messaggi.ui.messagingAppIndexFor
import io.github.enricof64.eri.messaggi.ui.shortChipLabel
import io.github.enricof64.eri.messaggi.ui.totalUnreadCount
import io.github.enricof64.eri.messaggi.ui.unreadCountFor
import kotlin.test.Test
import kotlin.test.assertEquals

/** [messagingAppIndexFor] (DESIGN.md §2 account index badge): the UI-only ordinal lookup that
 * stands in, for this stage, for a full `Account` model — see that function's own doc for why
 * SMS/RCS never gets an index here. */
class MessagingAppPresentationTest {
    private fun room(source: RoomSource, categories: Set<ChatCategory> = emptySet()) =
        ChatRoom(roomId = "!room:example.org", displayName = "Alice", source = source, categories = categories)

    private val waFirst = ChatCategory("wa-first", "WA FR", RoomSource.WHATSAPP)
    private val waSecond = ChatCategory("wa-second", "WA IT", RoomSource.WHATSAPP)
    private val smsShared = ChatCategory("sms-rcs", "SMS/RCS", RoomSource.SMS_RCS)

    @Test fun noIndexForTheOnlyWhatsappAccount() {
        val allCategories = listOf(waFirst)
        assertEquals(0, messagingAppIndexFor(room(RoomSource.WHATSAPP, setOf(waFirst)), allCategories))
    }

    @Test fun noIndexForTheFirstOfTwoWhatsappAccounts() {
        val allCategories = listOf(waFirst, waSecond)
        assertEquals(0, messagingAppIndexFor(room(RoomSource.WHATSAPP, setOf(waFirst)), allCategories))
    }

    @Test fun indexTwoForTheSecondWhatsappAccount() {
        val allCategories = listOf(waFirst, waSecond)
        assertEquals(2, messagingAppIndexFor(room(RoomSource.WHATSAPP, setOf(waSecond)), allCategories))
    }

    @Test fun smsRcsNeverGetsAnIndex() {
        // Every SMS/RCS login collapses onto one shared category (see ChatCategory's own doc) —
        // there is no per-room field today to tell two SMS numbers apart.
        val allCategories = listOf(waFirst, waSecond, smsShared)
        assertEquals(0, messagingAppIndexFor(room(RoomSource.SMS_RCS, setOf(smsShared)), allCategories))
    }

    @Test fun noCategoryMatchFallsBackToZero() {
        // A room not yet linked to any account space (right after joining, or an unlinked
        // WhatsApp community chat — see RoomAccumulator's own doc) must never crash or guess.
        assertEquals(0, messagingAppIndexFor(room(RoomSource.WHATSAPP), listOf(waFirst, waSecond)))
    }

    // Regression for the real "Amore" group (both of Enrico's own WhatsApp numbers are members
    // of the same bridged group, so the room is an `m.space.child` of BOTH account spaces — see
    // ChatCategory's and ChatRoom.categories's own docs). Before this fix,
    // `room.categories.firstOrNull { ... }` picked ONE of the two arbitrarily and asserted it as
    // the account badge's index — verified live against the real bridge/homeserver on
    // 2026-11-12 that this can never be made correct by reading a different Matrix signal
    // instead (see messagingAppIndexFor's own doc): mautrix-whatsapp's per-portal
    // "preferred login for sending" is not published as Matrix state or over its provisioning
    // API at all. `0` (no numeral) is the only answer that is never wrong.
    @Test fun ambiguousMultiAccountRoomGetsNoIndexEither() {
        val allCategories = listOf(waFirst, waSecond)
        assertEquals(0, messagingAppIndexFor(room(RoomSource.WHATSAPP, setOf(waFirst, waSecond)), allCategories))
    }

    @Test fun frenchWhatsappNumberShortensToWaFr() {
        val category = ChatCategory("wa-fr", "WhatsApp (+33 6 39 98 00 01)", RoomSource.WHATSAPP)
        assertEquals("WA FR", shortChipLabel(category))
    }

    @Test fun italianWhatsappNumberShortensToWaIt() {
        val category = ChatCategory("wa-it", "+39 345 123 4567", RoomSource.WHATSAPP)
        assertEquals("WA IT", shortChipLabel(category))
    }

    @Test fun unknownCallingCodeFallsBackToTheRawLabel() {
        // A third WhatsApp number this stage has never seen — never guess a country for it.
        val category = ChatCategory("wa-other", "+1 555 0100", RoomSource.WHATSAPP)
        assertEquals("+1 555 0100", shortChipLabel(category))
    }

    @Test fun smsRcsLabelIsNeverRewritten() {
        assertEquals("SMS/RCS", shortChipLabel(smsShared))
    }

    // [combinedAccountLabel] — the header subtitle/"INVIA CON" label for a room's own-source
    // categories (see that function's own doc for the real "Amore" group this fixes).

    @Test fun combinedAccountLabelIsUnchangedForTheOrdinarySingleAccountRoom() {
        assertEquals("WA FR", combinedAccountLabel(setOf(waFirst)))
    }

    @Test fun combinedAccountLabelJoinsBothAccountsForASharedGroup() {
        // Order must not depend on Set iteration order (sync/restore order is not meaningful) —
        // both orderings of the input must sort back to the same, stable "WA FR + WA IT".
        assertEquals("WA FR + WA IT", combinedAccountLabel(listOf(waFirst, waSecond)))
        assertEquals("WA FR + WA IT", combinedAccountLabel(listOf(waSecond, waFirst)))
    }

    @Test fun combinedAccountLabelIsNullWithNoCategoryAtAll() {
        // Caller then falls back to ChatRoom.displayName — see the function's own doc.
        assertEquals(null, combinedAccountLabel(emptySet()))
    }

    // [channelUnreadCount] — the "Canali" filter chip's own unread badge (feature request).

    private fun roomWithPowerLevels(
        id: String,
        category: ChatCategory,
        unread: Int,
        myPowerLevel: Int = 0,
        sendMessageRequiredLevel: Int = 0,
        muted: Boolean = false,
    ) = ChatRoom(
        roomId = id, displayName = id, source = category.source,
        lastMessage = ChatMessage(eventId = "\$$id", roomId = id, sender = "@preview:example.org", senderName = id, body = "hi", timestampMillis = 0L, mine = false),
        unreadCount = unread, categories = setOf(category),
        myPowerLevel = myPowerLevel, sendMessageRequiredLevel = sendMessageRequiredLevel, muted = muted,
    )

    @Test fun channelUnreadCountSumsOnlyChannelRoomsAcrossEveryAccount() {
        val rooms = listOf(
            roomWithPowerLevels("!chat", waFirst, unread = 5),
            roomWithPowerLevels("!channel-wa", waFirst, unread = 2, sendMessageRequiredLevel = 50),
            roomWithPowerLevels("!channel-sms", smsShared, unread = 3, sendMessageRequiredLevel = 50),
        )
        assertEquals(5, channelUnreadCount(rooms))
    }

    @Test fun channelUnreadCountHonoursTheManualOverride() {
        val rooms = listOf(roomWithPowerLevels("!manual", waFirst, unread = 4))
        assertEquals(0, channelUnreadCount(rooms))
        assertEquals(4, channelUnreadCount(rooms, channelOverrides = mapOf("!manual" to true)))
    }

    // ── Muted-room exclusion from every aggregate total (feature request: "se è silenziato vuol
    // dire che non me ne frega niente" — a muted room must not inflate an unread total). ──

    @Test fun totalUnreadCountExcludesMutedRooms() {
        val rooms = listOf(
            roomWithPowerLevels("!loud", waFirst, unread = 3),
            roomWithPowerLevels("!muted", waFirst, unread = 7, muted = true),
        )
        assertEquals(3, totalUnreadCount(rooms))
    }

    @Test fun unreadCountForExcludesMutedRooms() {
        val rooms = listOf(
            roomWithPowerLevels("!loud", waFirst, unread = 3),
            roomWithPowerLevels("!muted", waFirst, unread = 7, muted = true),
            roomWithPowerLevels("!other-account", waSecond, unread = 9),
        )
        assertEquals(3, unreadCountFor(waFirst, rooms))
    }

    @Test fun channelUnreadCountExcludesMutedChannels() {
        val rooms = listOf(
            roomWithPowerLevels("!channel-loud", waFirst, unread = 2, sendMessageRequiredLevel = 50),
            roomWithPowerLevels("!channel-muted", waFirst, unread = 6, sendMessageRequiredLevel = 50, muted = true),
        )
        assertEquals(2, channelUnreadCount(rooms))
    }
}
