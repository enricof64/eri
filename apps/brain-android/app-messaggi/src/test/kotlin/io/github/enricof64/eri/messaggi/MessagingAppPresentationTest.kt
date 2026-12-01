// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi

import io.github.enricof64.eri.messaggi.domain.ChatCategory
import io.github.enricof64.eri.messaggi.domain.ChatMessage
import io.github.enricof64.eri.messaggi.domain.ChatRoom
import io.github.enricof64.eri.messaggi.domain.MessagingAccount
import io.github.enricof64.eri.messaggi.domain.RoomSource
import io.github.enricof64.eri.messaggi.ui.channelUnreadCount
import io.github.enricof64.eri.messaggi.ui.combinedAccountLabel
import io.github.enricof64.eri.messaggi.ui.messagingAppIndexFor
import io.github.enricof64.eri.messaggi.ui.resolvePreferredLoginLabel
import io.github.enricof64.eri.messaggi.ui.shortChipLabel
import io.github.enricof64.eri.messaggi.ui.totalUnreadCount
import io.github.enricof64.eri.messaggi.ui.unreadCountFor
import io.github.enricof64.eri.shared.model.PreferredLoginResult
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

    // Regression for the real "Amore" group (both of the owner's own WhatsApp numbers are members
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

    // [resolvePreferredLoginLabel] — #268's real fix: resolve ONE login for an ambiguous room
    // instead of settling for [combinedAccountLabel]'s honest-but-combined "WA FR + WA IT".

    private val waFirstAccount = MessagingAccount("wa-first", "WA FR", RoomSource.WHATSAPP, "33600000001@s.whatsapp.net", "!mgmt1:example.org")
    private val waSecondAccount = MessagingAccount("wa-second", "WA IT", RoomSource.WHATSAPP, "39300000002@s.whatsapp.net", "!mgmt2:example.org")
    private val accounts = listOf(waFirstAccount, waSecondAccount)

    @Test fun resolvesToTheSetLogin() {
        val result = PreferredLoginResult(status = "set", loginId = waFirstAccount.loginId)
        assertEquals("WA FR", resolvePreferredLoginLabel(listOf(waFirst, waSecond), accounts, result))
    }

    @Test fun resolvesToTheOtherSetLogin() {
        val result = PreferredLoginResult(status = "set", loginId = waSecondAccount.loginId)
        assertEquals("WA IT", resolvePreferredLoginLabel(listOf(waFirst, waSecond), accounts, result))
    }

    @Test fun notAmbiguousIsNullEvenWhenTheProxySaysSet() {
        // Nothing to resolve for an ordinary single-account room — a defensive null, not a crash,
        // even if the caller mistakenly asked anyway.
        val result = PreferredLoginResult(status = "set", loginId = waFirstAccount.loginId)
        assertEquals(null, resolvePreferredLoginLabel(listOf(waFirst), accounts, result))
    }

    @Test fun notSetIsNull() {
        // The common case for a freshly-ambiguous room: nobody has run `!wa set-preferred-login`
        // yet. Caller falls back to combinedAccountLabel, never guesses.
        val result = PreferredLoginResult(status = "not_set", loginId = null)
        assertEquals(null, resolvePreferredLoginLabel(listOf(waFirst, waSecond), accounts, result))
    }

    @Test fun ambiguousAtTheBridgeIsNull() {
        val result = PreferredLoginResult(status = "ambiguous", loginId = null)
        assertEquals(null, resolvePreferredLoginLabel(listOf(waFirst, waSecond), accounts, result))
    }

    @Test fun unknownRoomIsNull() {
        val result = PreferredLoginResult(status = "unknown_room", loginId = null)
        assertEquals(null, resolvePreferredLoginLabel(listOf(waFirst, waSecond), accounts, result))
    }

    @Test fun proxyUnreachableOrMisconfiguredIsNull() {
        // The server itself answers "unknown" (never an error status) on any proxy outage/
        // misconfiguration — see PreferredLoginResult's own doc.
        val result = PreferredLoginResult(status = "unknown", loginId = null)
        assertEquals(null, resolvePreferredLoginLabel(listOf(waFirst, waSecond), accounts, result))
    }

    @Test fun unmappableLoginIdIsNullNeverAssertsAGuess() {
        // A login id the bridge returned that this client has not discovered a space/account for
        // yet — never half-guess by falling back to one of the known accounts regardless.
        val result = PreferredLoginResult(status = "set", loginId = "99900000003@s.whatsapp.net")
        assertEquals(null, resolvePreferredLoginLabel(listOf(waFirst, waSecond), accounts, result))
    }

    @Test fun matchedAccountNotAmongTheRoomsOwnCategoriesIsNull() {
        // The bridge says a login is preferred, and this client DOES know that login — but for a
        // category that is not actually one of this room's own (`ownCategories`): the bridge and
        // this client's view of the room would then disagree. Never trust that over the honest
        // combined label.
        val thirdAccount = MessagingAccount("wa-third", "WA ??", RoomSource.WHATSAPP, "49100000004@s.whatsapp.net", "!mgmt3:example.org")
        val result = PreferredLoginResult(status = "set", loginId = thirdAccount.loginId)
        assertEquals(null, resolvePreferredLoginLabel(listOf(waFirst, waSecond), accounts + thirdAccount, result))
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
