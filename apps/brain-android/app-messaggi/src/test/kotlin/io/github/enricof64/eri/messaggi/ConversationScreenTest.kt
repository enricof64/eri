// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi

import io.github.enricof64.eri.messaggi.domain.ChatMessage
import io.github.enricof64.eri.messaggi.domain.RoomMention
import io.github.enricof64.eri.messaggi.ui.CHAT_ASSIST_MAX_MESSAGES
import io.github.enricof64.eri.messaggi.ui.PickedMedia
import io.github.enricof64.eri.messaggi.ui.StagedAttachment
import io.github.enricof64.eri.messaggi.ui.activeMentions
import io.github.enricof64.eri.messaggi.ui.buildChatAssistMessages
import io.github.enricof64.eri.messaggi.ui.canSendComposer
import io.github.enricof64.eri.messaggi.ui.isGroupConversation
import io.github.enricof64.eri.messaggi.ui.normalizedAmplitude
import io.github.enricof64.eri.messaggi.ui.trailingMentionQuery
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

/**
 * [isGroupConversation] (restyle stage 3, DESIGN.md §3's own explicit bug report: "today 'Edo'
 * appears above every message" in a 1:1 chat) — the sender-name-above-every-bubble bug had two
 * parts: [io.github.enricof64.eri.messaggi.ui.ConversationScreen] used to show a name on EVERY
 * non-mine message regardless of this check at all (fixed separately, in the composable itself,
 * not testable here without Robolectric), and this function itself used to count ALL distinct
 * senders including the owner's own account/ghost, which the "own-ghost" test below reproduces.
 */
class ConversationScreenTest {
    private fun msg(sender: String, mine: Boolean, eventId: String = sender, msgtype: String = "m.text") =
        ChatMessage(eventId = eventId, roomId = "!room:example.org", sender = sender, senderName = sender, body = "hi", timestampMillis = 0L, mine = mine, msgtype = msgtype)

    @Test fun aPlainOneOnOneIsNotAGroup() {
        val messages = listOf(
            msg("@alice:example.org", mine = false, eventId = "\$1"),
            msg("@enrico:example.org", mine = true, eventId = "\$2"),
            msg("@alice:example.org", mine = false, eventId = "\$3"),
        )
        assertFalse(isGroupConversation(messages))
    }

    @Test fun ownGhostAttributionNeverMisclassifiesAOneOnOneAsAGroup() {
        // The live bug this guards against (see RoomAccumulator.isOwnGhost's own doc): a WhatsApp
        // 1:1 can carry the owner's OWN messages under a ghost MXID distinct from his real account,
        // interleaved with correctly-attributed ones. `mine=true` on the ghost-attributed message
        // is what display already uses to put it on the right side (see ChatMessage's own doc) —
        // [isGroupConversation] must therefore key off `mine`, never off the raw sender set, or
        // this would read as three distinct people instead of two.
        val messages = listOf(
            msg("@alice:example.org", mine = false, eventId = "\$1"),
            msg("@enrico:example.org", mine = true, eventId = "\$2"),
            msg("@enrico-ghost-123:example.org", mine = true, eventId = "\$3"),
            msg("@alice:example.org", mine = false, eventId = "\$4"),
        )
        assertFalse(isGroupConversation(messages))
    }

    @Test fun aBridgeNoticeIsNeverCountedAsASender() {
        val messages = listOf(
            msg("@alice:example.org", mine = false, eventId = "\$1"),
            msg("@whatsappbot:example.org", mine = false, eventId = "\$2", msgtype = "m.notice"),
        )
        assertFalse(isGroupConversation(messages))
    }

    @Test fun twoDistinctNonMineSendersIsARealGroup() {
        val messages = listOf(
            msg("@alice:example.org", mine = false, eventId = "\$1"),
            msg("@bob:example.org", mine = false, eventId = "\$2"),
            msg("@enrico:example.org", mine = true, eventId = "\$3"),
        )
        assertTrue(isGroupConversation(messages))
    }

    @Test fun emptyHistoryIsNotAGroup() {
        assertFalse(isGroupConversation(emptyList()))
    }

    // ── [canSendComposer] (FIX 5, real-device report: "quando scatto un'immagine...
    // invia immediatamente... invece dovrebbe tornare sul messaggio" — a staged photo with an
    // empty draft must still count as something to send, same as WhatsApp). ──

    private val stagedPhoto = StagedAttachment(PickedMedia(bytes = ByteArray(0), filename = "foto.jpg", mimeType = "image/jpeg"), isVideo = false)

    @Test fun blankDraftWithNoStagedAttachmentCannotSend() {
        assertFalse(canSendComposer(draft = "", stagedAttachment = null))
    }

    @Test fun nonBlankDraftAloneCanSend() {
        assertTrue(canSendComposer(draft = "ciao", stagedAttachment = null))
    }

    @Test fun stagedAttachmentAloneWithABlankDraftCanStillSend() {
        // The exact bug this fixes: a just-taken photo with no caption typed yet.
        assertTrue(canSendComposer(draft = "", stagedAttachment = stagedPhoto))
    }

    @Test fun stagedAttachmentWithACaptionCanSend() {
        assertTrue(canSendComposer(draft = "guarda qui", stagedAttachment = stagedPhoto))
    }

    // ── [trailingMentionQuery] (feature request: "@" mention autocomplete — this composer's
    // `draft` is a plain `String`, no cursor tracking, so only the END of the text is checked). ──

    @Test fun noAtSignAtAllIsNoMentionQuery() {
        assertNull(trailingMentionQuery("ciao a tutti"))
    }

    @Test fun aTrailingBareAtSignIsAnEmptyQuery() {
        assertEquals("", trailingMentionQuery("ciao @"))
    }

    @Test fun aTrailingAtSignWithPartialTextIsThatQuery() {
        assertEquals("mar", trailingMentionQuery("ciao @mar"))
    }

    @Test fun anAtSignFollowedByWhitespaceIsNoLongerTheTrailingToken() {
        // The user kept typing past the mention — "@mar " is no longer a live query.
        assertNull(trailingMentionQuery("ciao @mar "))
    }

    @Test fun anAtSignGluedToThePrecedingCharacterIsNotAMentionTrigger() {
        // Same convention WhatsApp/Element use — an email-shaped "name@host" never triggers it.
        assertNull(trailingMentionQuery("mario@example.com"))
    }

    @Test fun anAtSignAtTheVeryStartOfTheDraftIsStillAValidTrigger() {
        assertEquals("", trailingMentionQuery("@"))
    }

    // ── [activeMentions] (re-filters the composer's tracked selections against the FINAL draft
    // right before sending — the owner can select a suggestion then delete it before hitting send). ──

    private val marco = RoomMention("@marco:example.org", "Marco")
    private val giulia = RoomMention("@giulia:example.org", "Giulia")

    @Test fun keepsAMentionWhoseTextIsStillInTheDraft() {
        assertEquals(listOf(marco), activeMentions("Ciao @Marco, come va?", listOf(marco)))
    }

    @Test fun dropsAMentionWhoseTextWasDeletedFromTheDraft() {
        assertEquals(emptyList<RoomMention>(), activeMentions("Ciao, come va?", listOf(marco)))
    }

    @Test fun keepsOnlyTheMentionsStillPresentOutOfSeveral() {
        assertEquals(listOf(giulia), activeMentions("Ciao @Giulia", listOf(marco, giulia)))
    }

    // ── [normalizedAmplitude] (feature request, Part A point 2: the live recording indicator's
    // pulsing dot) — the one piece of that indicator testable without a real `MediaRecorder`,
    // see that function's own doc on why [io.github.enricof64.eri.messaggi.data.VoiceRecorder.
    // currentAmplitude] supplying its raw input is not. ──

    @Test fun zeroAmplitudeSitsAtTheVisibleFloor() {
        // Same "never a true 0f" convention `bucketize` already documents for the received-
        // voice-note waveform — a dot that can fully vanish reads as "broken", not "quiet".
        assertEquals(0.22f, normalizedAmplitude(0))
    }

    @Test fun negativeAmplitudeIsClampedToTheFloorNotNegative() {
        // `MediaRecorder.getMaxAmplitude()` is documented 0+, but this must not propagate a
        // negative value into `Modifier.scale` either way.
        assertEquals(0.22f, normalizedAmplitude(-50))
    }

    @Test fun maxAmplitudeReachesFullScale() {
        assertEquals(1f, normalizedAmplitude(32_767))
    }

    @Test fun aboveMaxAmplitudeIsClampedToFullScaleNotOverdriven() {
        assertEquals(1f, normalizedAmplitude(60_000))
    }

    @Test fun amplitudeOrderingIsPreserved() {
        assertTrue(normalizedAmplitude(500) < normalizedAmplitude(8_000))
        assertTrue(normalizedAmplitude(8_000) < normalizedAmplitude(32_000))
    }

    @Test fun sqrtCompressionMakesQuietSoundsReadLouderThanALinearScaleWould() {
        // Half of max amplitude reads well above half-scale visually (sqrt(0.5) ≈ 0.71) — this is
        // the whole point of using sqrt rather than a plain linear map (see the function's own
        // doc: normal speech should not barely move the dot).
        val half = normalizedAmplitude(16_384)
        assertTrue(half > 0.6f)
    }

    // ── [buildChatAssistMessages] (chat assist panel: Riassunto/Chiedi a ERI/Bozza di risposta) ──

    private fun chatMsg(sender: String, senderName: String, body: String, mine: Boolean, msgtype: String = "m.text", isVoice: Boolean = false) =
        ChatMessage(
            eventId = "\$$sender-$body".take(40), roomId = "!room:example.org", sender = sender, senderName = senderName,
            body = body, timestampMillis = 0L, mine = mine, msgtype = msgtype, mediaIsVoice = isVoice,
        )

    @Test fun aFromMeRowIsAlwaysSentAsMeRegardlessOfItsOwnSenderName() {
        // The server's `ChatMessageIn.sender` is `min_length=1` and ignores it for a `from_me`
        // row anyway (`messaging.py`'s own `_render_transcript`): a blank/omitted sender there
        // would 422 the whole call for no benefit, so this always sends a real, non-blank value.
        val row = buildChatAssistMessages(listOf(chatMsg("@enrico:example.org", "", "ci vediamo stasera?", mine = true))).single()
        assertEquals("Me", row.sender)
        assertTrue(row.fromMe)
    }

    @Test fun aBlankSenderNameFromSomeoneElseFallsBackToAPlaceholderNeverBlank() {
        val row = buildChatAssistMessages(listOf(chatMsg("@lid-ghost:example.org", "", "ciao", mine = false))).single()
        assertEquals("?", row.sender)
        assertFalse(row.fromMe)
    }

    @Test fun aRealSenderNameIsPassedThroughUnchanged() {
        val row = buildChatAssistMessages(listOf(chatMsg("@marco:example.org", "Marco Neri", "ci vediamo stasera", mine = false))).single()
        assertEquals("Marco Neri", row.sender)
        assertEquals("ci vediamo stasera", row.body)
    }

    @Test fun nonTextMessagesBecomeAShortPlaceholderNeverARawFilenameOrBlankBody() {
        val photo = chatMsg("@marco:example.org", "Marco", body = "image.jpg", mine = false, msgtype = "m.image")
        val voice = chatMsg("@marco:example.org", "Marco", body = "", mine = false, msgtype = "m.audio", isVoice = true)
        val audio = chatMsg("@marco:example.org", "Marco", body = "", mine = false, msgtype = "m.audio", isVoice = false)
        val rows = buildChatAssistMessages(listOf(photo, voice, audio))
        assertEquals("[photo]", rows[0].body)
        assertEquals("[voice note]", rows[1].body)
        assertEquals("[audio]", rows[2].body)
    }

    @Test fun onlyTheMostRecentWindowIsSent() {
        // 35 messages, window of 10: the oldest 25 must be dropped, never the newest ones — the
        // opposite truncation direction from a plain `_clip` (see `messaging.py`'s own
        // `_render_transcript` doc, mirrored client-side here).
        val messages = (1..35).map { chatMsg("@marco:example.org", "Marco", body = "msg$it", mine = false) }
        val rows = buildChatAssistMessages(messages, maxMessages = 10)
        assertEquals(10, rows.size)
        assertEquals("msg26", rows.first().body)
        assertEquals("msg35", rows.last().body)
    }

    @Test fun defaultWindowMatchesTheServersOwnCap() {
        assertEquals(30, CHAT_ASSIST_MAX_MESSAGES)
    }

    @Test fun aVeryLongBodyIsClippedNotSentRawAndNot422ed() {
        val huge = "x".repeat(10_000)
        val row = buildChatAssistMessages(listOf(chatMsg("@marco:example.org", "Marco", huge, mine = false))).single()
        assertTrue(row.body.length <= 4_000, "expected body clipped to <=4000 chars, was ${row.body.length}")
    }

    @Test fun emptyHistoryProducesAnEmptyRequestNeverACrash() {
        assertTrue(buildChatAssistMessages(emptyList()).isEmpty())
    }
}
