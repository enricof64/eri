// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.conversation.ConversationReducer
import io.github.enricof64.eri.chat.conversation.ConversationState
import io.github.enricof64.eri.chat.conversation.ReplyQuote
import io.github.enricof64.eri.chat.conversation.Role
import io.github.enricof64.eri.chat.conversation.UiMessage
import io.github.enricof64.eri.shared.history.HistoryConversation
import io.github.enricof64.eri.shared.history.HistoryMessage
import io.github.enricof64.eri.shared.history.ReplyRef
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** SPEC §350.3: the pure rules of the quoted reply (who can be replied to, the chip, where the original is). */
class ReplyQuoteTest {
    private fun conv(readOnly: Boolean = false, channel: String = "app", category: String? = "chat") =
        HistoryConversation(id = "c1", channel = channel, category = category, readOnly = readOnly)

    private fun state(vararg m: UiMessage, readOnly: Boolean = false, hasMore: Boolean = false) =
        ConversationState(conversation = conv(readOnly), messages = m.toList(), hasMore = hasMore)

    private val q = UiMessage("m1", Role.USER, "Which probe reads high?")
    private val a = UiMessage("m2", Role.ASSISTANT, "The left one.")

    @Test fun repliesAreOfferedOnStoredMessagesOfAChatThatTakesTurns() {
        val s = state(q, a)
        assertTrue(ReplyQuote.canReply(s, q))
        assertTrue(ReplyQuote.canReply(s, a))
    }

    @Test fun noReplyInAReadOnlyChatNorOfflineNorOnThePhoneNorWhileEditing() {
        assertFalse(ReplyQuote.canReply(state(q, readOnly = true), q))
        assertFalse(ReplyQuote.canReply(state(q).copy(offlineCopy = true), q))
        assertFalse(ReplyQuote.canReply(state(q).copy(phonePick = true), q))
        assertFalse(ReplyQuote.canReply(state(q), q, editing = true))
        assertFalse(ReplyQuote.canReply(ConversationState(messages = listOf(q)), q), "a chat not created yet has nothing to quote")
    }

    @Test fun noReplyOnLocalStreamingErrorOrSystemRows() {
        val s = state(q)
        assertFalse(ReplyQuote.canReply(s, UiMessage("local-u-1", Role.USER, "hi")))
        assertFalse(ReplyQuote.canReply(s, a.copy(streaming = true)))
        assertFalse(ReplyQuote.canReply(s, a.copy(isError = true)))
        assertFalse(ReplyQuote.canReply(s, UiMessage("b", Role.USER, "done", kind = UiMessage.KIND_BACKGROUND_RESULT)))
        assertFalse(ReplyQuote.canReply(s, a.copy(text = "  ")))
    }

    @Test fun chipHoldsRoleNameAndAnExcerptCutAt200() {
        val c = ReplyQuote.chipOf(q.copy(senderName = "Alice"))
        assertEquals(ReplyRef(id = "m1", role = "user", name = "Alice", excerpt = "Which probe reads high?"), c)
        assertEquals("", ReplyQuote.chipOf(a).name)
        assertEquals("assistant", ReplyQuote.chipOf(a).role)
        val long = ReplyQuote.excerptOf("word ".repeat(100))
        assertEquals(ReplyQuote.EXCERPT_MAX, long.length)
        assertTrue(long.endsWith("…"))
        assertEquals("a b c", ReplyQuote.excerptOf(" a\n\n b \t c "))
    }

    @Test fun theTurnCarriesTheQuoteOnlyInTheConversationItWasChosenIn() {
        val chip = ReplyQuote.chipOf(q)
        assertEquals("m1", ReplyQuote.target(chip, "c1", "c1"))
        assertNull(ReplyQuote.target(chip, "c1", "c2"))
        assertNull(ReplyQuote.target(null, "c1", "c1"))
        assertNull(ReplyQuote.target(chip, null, null))
    }

    @Test fun whatsappConversationsAreRecognisedByChannelOrCategory() {
        assertTrue(ReplyQuote.isWhatsApp(conv(channel = "whatsapp", category = null)))
        assertTrue(ReplyQuote.isWhatsApp(conv(channel = "app", category = "whatsapp")))
        assertFalse(ReplyQuote.isWhatsApp(conv()))
        assertFalse(ReplyQuote.isWhatsApp(null))
    }

    @Test fun externalQuotesAndQuotesWithoutAnIdAreNotTappable() {
        assertTrue(ReplyQuote.tappable(ReplyRef(id = "m1", excerpt = "x")))
        assertFalse(ReplyQuote.tappable(ReplyRef(id = "m1", excerpt = "x", external = true)))
        assertFalse(ReplyQuote.tappable(ReplyRef(id = null, excerpt = "x")))
    }

    @Test fun locateFindsItAsksForOlderPagesOrGivesUp() {
        assertEquals(ReplyQuote.Where.Found(1), ReplyQuote.locate(state(q, a), "m2"))
        assertEquals(ReplyQuote.Where.LoadMore, ReplyQuote.locate(state(a, hasMore = true), "m1"))
        assertEquals(ReplyQuote.Where.Missing, ReplyQuote.locate(state(a), "m1"))
    }

    @Test fun writerNameFallsBackToYouOrTheAssistant() {
        assertEquals("Alice", ReplyQuote.who(ReplyRef(role = "user", name = "Alice"), "You", "ERI"))
        assertEquals("You", ReplyQuote.who(ReplyRef(role = "user"), "You", "ERI"))
        assertEquals("ERI", ReplyQuote.who(ReplyRef(role = "assistant"), "You", "ERI"))
    }

    @Test fun archiveMessagesCarryTheirQuoteAndAnEmptyOneIsDropped() {
        val ref = ReplyRef(id = "m1", role = "user", name = "", excerpt = "Which probe reads high?")
        val u = ConversationReducer.fromArchive(HistoryMessage(id = "m3", role = "user", content = "the left one", replyTo = ref))
        assertEquals(ref, u.replyTo)
        assertNull(ConversationReducer.fromArchive(HistoryMessage(id = "m4", role = "user", content = "x", replyTo = ref.copy(excerpt = ""))).replyTo)
        assertNull(ConversationReducer.fromArchive(HistoryMessage(id = "m5", role = "user", content = "x")).replyTo)
    }

    @Test fun theOptimisticBubbleShowsTheQuoteUntilTheReload() {
        val ref = ReplyQuote.chipOf(a)
        val s = ConversationReducer.userTurn(state(q, a), "t1", "and the right one?", replyTo = ref)
        assertEquals(ref, s.messages.first { it.id == "local-u-t1" }.replyTo)
        assertNull(ConversationReducer.userTurn(state(q, a), "t2", "hi").messages.first { it.id == "local-u-t2" }.replyTo)
    }
}
