// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi

import io.github.enricof64.eri.messaggi.domain.ChatCategory
import io.github.enricof64.eri.messaggi.domain.ChatMessage
import io.github.enricof64.eri.messaggi.domain.ChatRoom
import io.github.enricof64.eri.messaggi.domain.RoomSource
import io.github.enricof64.eri.messaggi.domain.sms.LocalSmsMessage
import io.github.enricof64.eri.messaggi.domain.sms.SmsAddress
import io.github.enricof64.eri.messaggi.domain.sms.SmsMerge
import io.github.enricof64.eri.messaggi.domain.sms.UnifiedRooms
import io.github.enricof64.eri.messaggi.domain.sms.localRoomId
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

private const val ROOM = "!room:example.org"
private const val T0 = 1_700_000_000_000L

private fun mx(id: String, body: String, ts: Long, mine: Boolean = false, type: String = "m.text", sender: String = "@ghost:example.org") =
    ChatMessage(eventId = id, roomId = ROOM, sender = if (mine) "@me:example.org" else sender, senderName = "x", body = body, timestampMillis = ts, mine = mine, msgtype = type)

private fun loc(
    n: Int, body: String, ts: Long, outgoing: Boolean = false, address: String = "+33612345678", key: String = "612345678",
    sent: Long? = null, read: Boolean = true, mms: Boolean = false, media: Boolean = false,
) = LocalSmsMessage(
    id = "sms:$n", threadId = 1, address = address, key = key, body = body, timestampMillis = ts, sentTimestampMillis = sent,
    outgoing = outgoing, read = read, isMms = mms, hasMedia = media,
)

class SmsMergeTest {
    private fun merge(matrix: List<ChatMessage>, local: List<LocalSmsMessage>) = SmsMerge.mergeConversation(ROOM, matrix, local, "MMS")

    @Test fun sameMessageInBothSourcesShowsOnceAndMatrixWins() {
        val out = merge(listOf(mx("\$e1", "Salut  ça va ?", T0)), listOf(loc(1, "Salut ça va ?", T0 + 30_000)))
        assertEquals(1, out.size)
        assertEquals("\$e1", out[0].eventId)
        assertTrue(!out[0].fromPhone)
    }

    @Test fun localOnlyMessageIsKeptAndMarked() {
        val out = merge(listOf(mx("\$e1", "old", T0)), listOf(loc(1, "gap message", T0 + 10 * 60_000)))
        assertEquals(listOf("\$e1", "local-sms:sms:1"), out.map { it.eventId })
        assertTrue(out[1].fromPhone && !out[1].mine)
    }

    @Test fun outsideTheWindowIsNotADuplicate() {
        val out = merge(listOf(mx("\$e1", "ok", T0)), listOf(loc(1, "ok", T0 + 121_000)))
        assertEquals(2, out.size)
        assertEquals(1, merge(listOf(mx("\$e1", "ok", T0)), listOf(loc(1, "ok", T0 + 119_000))).size)
    }

    @Test fun sameBodyFromDifferentDirectionsIsNotMerged() {
        val out = merge(listOf(mx("\$e1", "ok", T0, mine = true)), listOf(loc(1, "ok", T0 + 5_000, outgoing = false)))
        assertEquals(2, out.size)
    }

    @Test fun sameBodyTwiceLegitimatelyPairsOneToOne() {
        // "ok" received twice 10 s apart, both present in both sources: 2 messages, not 1 and not 4.
        val matrix = listOf(mx("\$a", "ok", T0), mx("\$b", "ok", T0 + 10_000))
        val local = listOf(loc(1, "ok", T0 + 1_000), loc(2, "ok", T0 + 11_000))
        assertEquals(listOf("\$a", "\$b"), merge(matrix, local).map { it.eventId })
        // Only the first reached the bridge: the second stays as a local-only row.
        val out = merge(listOf(mx("\$a", "ok", T0)), local)
        assertEquals(listOf("\$a", "local-sms:sms:2"), out.map { it.eventId })
    }

    @Test fun nearDuplicateEditIsNotMergedBecauseItIsADifferentText() {
        val out = merge(listOf(mx("\$e1", "See you at 8", T0)), listOf(loc(1, "See you at 9", T0 + 1_000)))
        assertEquals(2, out.size)
    }

    @Test fun incomingUsesDateSentWhenCloser() {
        // The bridge stamped the network time; the provider `date` is when the phone stored it, 5 min later.
        val out = merge(listOf(mx("\$e1", "late", T0)), listOf(loc(1, "late", T0 + 300_000, sent = T0 + 2_000)))
        assertEquals(1, out.size)
    }

    @Test fun mediaOnlyMmsMatchesTheBridgeMediaEventAndOtherwiseGetsAPlaceholder() {
        val m = mx("\$img", "photo.jpg", T0, type = "m.image")
        assertEquals(listOf("\$img"), merge(listOf(m), listOf(loc(1, "", T0 + 3_000, mms = true, media = true))).map { it.eventId })
        val alone = merge(emptyList(), listOf(loc(1, "", T0, mms = true, media = true)))
        assertEquals("MMS", alone.single().body)
    }

    @Test fun noticesNeverMatch() {
        val out = merge(listOf(mx("\$n", "ok", T0, type = "m.notice")), listOf(loc(1, "ok", T0)))
        assertEquals(2, out.size)
    }

    @Test fun orderingIsStableAndMatrixFirstOnTies() {
        val out = merge(listOf(mx("\$z", "b", T0 + 100)), listOf(loc(1, "a", T0 + 100_000), loc(2, "c", T0 + 100)))
        assertEquals(listOf("\$z", "local-sms:sms:2", "local-sms:sms:1"), out.map { it.eventId })
    }

    @Test fun emptyLocalBodyWithoutMediaIsDropped() {
        assertEquals(0, merge(emptyList(), listOf(loc(1, "  ", T0))).size)
    }

    @Test fun failedOutgoingRowCarriesTheFailureMarkerAndCoversThePendingBubble() {
        val failed = loc(1, "sorry", T0 + 2_000, outgoing = true).copy(failed = true)
        val out = merge(emptyList(), listOf(failed))
        assertEquals("sorry" + SmsMerge.FAILED_SUFFIX, out.single().body)
        // The pending bubble (sent at T0) is replaced by the failed row, never kept next to a «sent» one.
        assertTrue(SmsMerge.pendingIsCovered("sorry", T0, out, 600_000))
    }

    @Test fun pendingBubbleStaysUntilTheProviderRowAppears() {
        val row = SmsMerge.toChatMessage(loc(1, "hi", T0 + 3_000, outgoing = true), ROOM, "MMS")!!
        assertTrue(SmsMerge.pendingIsCovered("hi", T0, listOf(row), 600_000))
        assertTrue(!SmsMerge.pendingIsCovered("hi", T0, emptyList(), 600_000))
        assertTrue(!SmsMerge.pendingIsCovered("other", T0, listOf(row), 600_000))
        assertTrue(!SmsMerge.pendingIsCovered("hi", T0 + 10_000, listOf(row.copy(timestampMillis = T0)), 600_000)) // older than the send
    }

    // ── unified conversation list ────────────────────────────────────────────────────────────

    private val smsCat = ChatCategory("sms-rcs", "SMS/RCS", RoomSource.SMS_RCS)
    private fun room(id: String, name: String, candidate: String?, last: Long, source: RoomSource = RoomSource.SMS_RCS, pinned: Boolean = false, unread: Int = 0) =
        ChatRoom(roomId = id, displayName = name, source = source, lastMessage = mx("\$l$id", "last", last), unreadCount = unread, contactPhoneCandidate = candidate, pinned = pinned)

    private fun unify(rooms: List<ChatRoom>, msgs: Map<String, List<ChatMessage>>, local: List<LocalSmsMessage>, names: Map<String, String> = emptyMap(), readUpTo: Long = 0) =
        UnifiedRooms.merge(rooms, msgs, local, smsCat, { readUpTo }, { names[it] }, "33", "MMS")

    @Test fun localThreadJoinsTheBridgeRoomByPhoneKey() {
        val r = room(ROOM, "Alice", "+33 6 12 34 56 78", T0)
        val out = unify(listOf(r), mapOf(ROOM to listOf(mx("\$e1", "hi", T0))), listOf(loc(1, "hi", T0), loc(2, "new", T0 + 600_000, read = false)))
        assertEquals(1, out.size)
        assertEquals(ROOM, out[0].roomId)
        assertEquals("612345678", out[0].smsKey)
        assertEquals("new", out[0].lastMessage?.body)
        assertEquals(1, out[0].unreadCount) // only the local-only one is added to the bridge's own count
    }

    @Test fun duplicatesDoNotInflateUnreadOrLastMessage() {
        val r = room(ROOM, "Alice", "+33612345678", T0 + 1000, unread = 1)
        val out = unify(listOf(r), mapOf(ROOM to listOf(mx("\$e1", "hi", T0))), listOf(loc(1, "hi", T0 + 500, read = false)))
        assertEquals(1, out[0].unreadCount)
    }

    @Test fun localOnlyThreadBecomesASyntheticRoomWithContactName() {
        val out = unify(emptyList(), emptyMap(), listOf(loc(1, "yo", T0, read = false)), names = mapOf("+33612345678" to "Alice"))
        val r = out.single()
        assertEquals(localRoomId("612345678"), r.roomId)
        assertEquals("Alice", r.displayName)
        assertEquals(setOf(smsCat), r.categories)
        assertEquals("+33612345678", r.contactPhoneCandidate)
        assertEquals(1, r.unreadCount)
    }

    @Test fun readWatermarkClearsLocalUnread() {
        val out = unify(emptyList(), emptyMap(), listOf(loc(1, "yo", T0, read = false)), readUpTo = T0)
        assertEquals(0, out.single().unreadCount)
    }

    @Test fun alphanumericAndShortCodeThreadsMatchTheirRoomByDisplayName() {
        val a = room("!a", "LA POSTE", null, T0)
        val s = room("!s", "38656", null, T0)
        val out = unify(
            listOf(a, s), emptyMap(),
            listOf(loc(1, "colis", T0, address = "LA POSTE", key = "a:LA POSTE"), loc(2, "code", T0, address = "38656", key = "s:38656")),
        )
        assertEquals(setOf("!a", "!s"), out.map { it.roomId }.toSet()) // no synthetic duplicates
        assertEquals("a:LA POSTE", out.first { it.roomId == "!a" }.smsKey)
    }

    @Test fun roomWithoutCandidateMatchesByContactNameAndGetsTheThreadAddressToReplyTo() {
        val r = room(ROOM, "Alice Martin", null, T0)
        val out = unify(listOf(r), emptyMap(), listOf(loc(1, "yo", T0)), names = mapOf("+33612345678" to "alice martin"))
        assertEquals(listOf(ROOM), out.map { it.roomId })
        // Without this the room would have no native-SMS channel and replies would go to a dead bridge.
        assertEquals("+33612345678", out.single().contactPhoneCandidate)
    }

    @Test fun anExistingCandidateIsNeverOverwritten() {
        val r = room(ROOM, "Alice", "+33 6 12 34 56 78", T0)
        assertEquals("+33 6 12 34 56 78", unify(listOf(r), emptyMap(), listOf(loc(1, "yo", T0))).single().contactPhoneCandidate)
    }

    @Test fun alphanumericThreadsGetNoReplyAddress() {
        val a = room("!a", "LA POSTE", null, T0)
        val out = unify(listOf(a), emptyMap(), listOf(loc(1, "colis", T0, address = "LA POSTE", key = "a:LA POSTE")))
        assertEquals(null, out.single().contactPhoneCandidate)
    }

    @Test fun whatsAppAndGroupRoomsNeverAbsorbASmsThread() {
        val wa = room("!wa", "Alice", "+33612345678", T0, source = RoomSource.WHATSAPP)
        val group = room("!g", "Famille", "+33612345678", T0)
        val groupMsgs = listOf(mx("\$1", "a", T0, sender = "@u1:x"), mx("\$2", "b", T0, sender = "@u2:x"))
        val out = unify(listOf(wa, group), mapOf("!g" to groupMsgs), listOf(loc(1, "yo", T0)))
        assertEquals(3, out.size)
        assertTrue(out.any { it.roomId == localRoomId("612345678") })
    }

    @Test fun pinnedFirstThenNewestAfterTheMerge() {
        val old = room("!old", "Old", "+33600000001", T0, pinned = true)
        val mid = room("!mid", "Mid", "+33600000002", T0 + 1000)
        val out = unify(listOf(mid, old), emptyMap(), listOf(loc(1, "fresh", T0 + 9000, address = "+33611111111", key = "611111111")))
        assertEquals(listOf("!old", localRoomId("611111111"), "!mid"), out.map { it.roomId })
    }

    @Test fun italianNumbersFormattedDifferentlyJoin() {
        val r = room(ROOM, "Bob", "+39 333 123 4567", T0)
        val key = SmsAddress.key("3331234567", "39")!!
        val out = UnifiedRooms.merge(listOf(r), emptyMap(), listOf(loc(1, "ciao", T0, address = "3331234567", key = key)), smsCat, { 0 }, { null }, "39", "MMS")
        assertEquals(listOf(ROOM), out.map { it.roomId })
    }
}
