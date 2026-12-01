// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi

import io.github.enricof64.eri.messaggi.domain.ChatMessage
import io.github.enricof64.eri.messaggi.domain.ChatRoom
import io.github.enricof64.eri.messaggi.domain.RoomMention
import io.github.enricof64.eri.messaggi.domain.RoomSource
import io.github.enricof64.eri.messaggi.domain.fileDisplayName
import io.github.enricof64.eri.messaggi.domain.mentionHighlightRanges
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** Verified live in Postgres, 2026-11-10 (see [RoomSource.fromProtocolId]'s own doc): an
 * account's own space carries bare `"gmessages"`, but every actual SMS/RCS portal carries
 * `"gmessages-rcs"` or `"gmessages-sms"` — before this fix only the bare id matched, so every
 * portal silently fell back to [RoomSource.OTHER]. */
class ChatModelsTest {
    private fun room(unreadCount: Int = 0, manuallyMarkedUnread: Boolean = false) = ChatRoom(
        roomId = "!room:example.org", displayName = "Test", source = RoomSource.WHATSAPP,
        unreadCount = unreadCount, manuallyMarkedUnread = manuallyMarkedUnread,
    )

    // Feature request ("come su whatsapp... rimettere la chat come da leggere"): [ChatRoom.showsAsUnread]
    // is the OR of the real count and the manual flag — neither alone, and never fabricating a
    // count out of the flag (see [ChatRoom.manuallyMarkedUnread]'s own doc).
    @Test fun showsAsUnreadIsTrueForARealUnreadCountAlone() {
        assertTrue(room(unreadCount = 1).showsAsUnread)
    }

    @Test fun showsAsUnreadIsTrueForTheManualFlagAloneWithNoRealUnreadMessages() {
        assertTrue(room(unreadCount = 0, manuallyMarkedUnread = true).showsAsUnread)
    }

    @Test fun showsAsUnreadIsFalseWhenNeitherSignalIsSet() {
        assertFalse(room(unreadCount = 0, manuallyMarkedUnread = false).showsAsUnread)
    }

    @Test fun showsAsUnreadIsTrueWhenBothSignalsAreSet() {
        assertTrue(room(unreadCount = 3, manuallyMarkedUnread = true).showsAsUnread)
    }
    @Test fun recognizesBothGmessagesPortalProtocolIds() {
        assertEquals(RoomSource.SMS_RCS, RoomSource.fromProtocolId("gmessages-sms"))
        assertEquals(RoomSource.SMS_RCS, RoomSource.fromProtocolId("gmessages-rcs"))
    }

    @Test fun recognizesTheBareGmessagesAccountSpaceIdToo() {
        assertEquals(RoomSource.SMS_RCS, RoomSource.fromProtocolId("gmessages"))
    }

    @Test fun recognizesWhatsapp() {
        assertEquals(RoomSource.WHATSAPP, RoomSource.fromProtocolId("whatsapp"))
    }

    @Test fun fallsBackToOtherForAnythingElse() {
        assertEquals(RoomSource.INSTAGRAM, RoomSource.fromProtocolId("instagram"))
        assertEquals(RoomSource.OTHER, RoomSource.fromProtocolId(null))
    }

    // ── [fileDisplayName] (bug fix: a real-device screenshot showed the file bubble labelled
    // plainly "File" instead of the real filename — see [ChatMessage.mediaFilename]'s own doc). ──

    private fun fileMessage(mediaFilename: String?, body: String) = ChatMessage(
        eventId = "\$1", roomId = "!room:example.org", sender = "@alice:example.org", senderName = "Alice",
        body = body, timestampMillis = 0L, mine = false, msgtype = "m.file", mediaFilename = mediaFilename,
    )

    @Test fun fileDisplayNamePrefersTheRealFilenameFieldOverBody() {
        // The exact live shape this fixes: the bridge left `body` generic while `filename`
        // carried the real name.
        assertEquals("fattura.pdf", fileMessage(mediaFilename = "fattura.pdf", body = "File").fileDisplayName)
    }

    @Test fun fileDisplayNameFallsBackToBodyWhenFilenameIsAbsent() {
        // Per the Matrix spec, `body` IS the filename whenever `filename` itself is absent.
        assertEquals("contratto.pdf", fileMessage(mediaFilename = null, body = "contratto.pdf").fileDisplayName)
    }

    @Test fun fileDisplayNameFallsBackToBodyWhenFilenameIsBlank() {
        assertEquals("contratto.pdf", fileMessage(mediaFilename = "   ", body = "contratto.pdf").fileDisplayName)
    }

    @Test fun fileDisplayNameIsNullWhenBothFieldsAreMissing() {
        // The caller (mediaPreviewText/FileBubble) is the one that falls back to a generic
        // placeholder string — this property itself never invents one.
        assertNull(fileMessage(mediaFilename = null, body = "").fileDisplayName)
    }

    // ── [mentionHighlightRanges] (feature request: "@" mention support — visually recognizing a
    // received/sent mention). [RoomMention.displayName] here is, per its own doc, the EXACT
    // literal text already present in the body — WITH a leading "@" for the owner's own composed
    // messages (the composer never strips it), WITHOUT one for a real incoming WhatsApp mention
    // (mautrix-whatsapp's own bridge replaces the WhatsApp "@<number>" token with the bare
    // resolved name — verified in `pkg/msgconv/from-whatsapp.go`'s `addMentions`). ──

    @Test fun findsABareNameAsAReceivedWhatsappMentionWouldHaveIt() {
        val ranges = mentionHighlightRanges("Ciao Marco, ci vediamo dopo?", listOf(RoomMention("@marco:example.org", "Marco")))
        assertEquals(listOf(5 until 10), ranges)
    }

    @Test fun findsAnAtPrefixedNameAsTheOwnersOwnSentMentionWouldHaveIt() {
        val ranges = mentionHighlightRanges("Ciao @Marco, ci vediamo dopo?", listOf(RoomMention("@marco:example.org", "@Marco")))
        assertEquals(listOf(5 until 11), ranges)
    }

    @Test fun skipsAMentionWhoseTextIsNotLiterallyInTheBody() {
        // The honest fallback case [JsonObject.mentionDisplayPairs] documents: an
        // `m.mentions`-only id with no matching pill resolves to the bare userId as a
        // placeholder, which is never going to be a literal substring of a real message body.
        val ranges = mentionHighlightRanges("Ciao a tutti", listOf(RoomMention("@ghost:example.org", "@ghost:example.org")))
        assertEquals(emptyList<IntRange>(), ranges)
    }

    @Test fun findsMultipleMentionsSortedByPosition() {
        val mentions = listOf(RoomMention("@bob:example.org", "Bob"), RoomMention("@alice:example.org", "Alice"))
        val ranges = mentionHighlightRanges("Alice e Bob sono qui", mentions)
        assertEquals(listOf(0 until 5, 8 until 11), ranges)
    }

    @Test fun blankDisplayNameIsSkippedRatherThanMatchingEverything() {
        val ranges = mentionHighlightRanges("Ciao a tutti", listOf(RoomMention("@ghost:example.org", "")))
        assertEquals(emptyList<IntRange>(), ranges)
    }
}
