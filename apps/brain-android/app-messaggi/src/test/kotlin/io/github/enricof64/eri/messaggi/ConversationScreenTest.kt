package io.github.enricof64.eri.messaggi

import io.github.enricof64.eri.messaggi.domain.ChatMessage
import io.github.enricof64.eri.messaggi.domain.RoomMention
import io.github.enricof64.eri.messaggi.ui.PickedMedia
import io.github.enricof64.eri.messaggi.ui.StagedAttachment
import io.github.enricof64.eri.messaggi.ui.activeMentions
import io.github.enricof64.eri.messaggi.ui.canSendComposer
import io.github.enricof64.eri.messaggi.ui.isGroupConversation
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
 * senders including Enrico's own account/ghost, which the "own-ghost" test below reproduces.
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
        // 1:1 can carry Enrico's OWN messages under a ghost MXID distinct from his real account,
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
    // right before sending — Enrico can select a suggestion then delete it before hitting send). ──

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
}
