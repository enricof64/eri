// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui

import io.github.enricof64.eri.chat.conversation.ConversationReducer
import io.github.enricof64.eri.chat.conversation.ConversationState
import io.github.enricof64.eri.chat.conversation.MessageRules
import io.github.enricof64.eri.chat.conversation.ReplyQuote
import io.github.enricof64.eri.chat.conversation.Role
import io.github.enricof64.eri.chat.conversation.UiMessage
import io.github.enricof64.eri.shared.history.HistoryConversation
import io.github.enricof64.eri.shared.history.MessageSiblings
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.model.ServerMessage
import io.github.enricof64.eri.shared.net.AssistFrame
import io.github.enricof64.eri.shared.net.AssistTransport
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.receiveAsFlow
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.runTest
import kotlin.test.AfterTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** SPEC §381: edit a sent question, reply with a quote, switch between branches: the controller and the drafts. */
@OptIn(ExperimentalCoroutinesApi::class)
class MessageActionsControllerTest {
    private val job = SupervisorJob()
    private val TestScope.scope get() = CoroutineScope(StandardTestDispatcher(testScheduler) + job)
    @AfterTest fun stop() { job.cancel() }

    private val chat = FixtureChatBackend.FIXTURE_BRANCH_CHAT

    /** The fixture with message actions on, recording what the socket is sent; [reply] answers a turn with an error frame instead. */
    private class Recording(val inner: FixtureChatBackend = FixtureChatBackend(pieceDelayMs = 0, filters = true), val fail: ServerMessage.Error? = null) : ChatBackend by inner {
        val sent = mutableListOf<ClientMessage.Text>()
        override suspend fun connect(hello: ClientMessage.Hello): AssistTransport {
            val real = inner.connect(hello)
            val errors = Channel<AssistFrame>(Channel.UNLIMITED)
            return object : AssistTransport {
                override val incoming: Flow<AssistFrame> = if (fail != null) errors.receiveAsFlow() else real.incoming
                override suspend fun send(message: ClientMessage) {
                    if (message is ClientMessage.Text) sent += message
                    if (fail != null) errors.send(AssistFrame.Message(fail.copy(turnId = (message as? ClientMessage.Text)?.turnId))) else real.send(message)
                }
                override suspend fun sendAudio(pcm: ByteArray) = real.sendAudio(pcm)
                override suspend fun close() = real.close()
            }
        }
    }

    private fun TestScope.controller(backend: ChatBackend, replyNotFound: String = "") = ChatHost(
        backend = backend, scope = scope, hello = { ClientMessage.Hello(deviceId = "dev", appVersion = "1") },
        describe = { it.message ?: "failed" }, connectionLost = "lost", replyNotFound = replyNotFound,
        newTurnId = generateSequence(1) { it + 1 }.map { "t$it" }.iterator().let { ids -> { ids.next() } },
    )

    private fun ChatHost.msg(id: String) = state.value.conversation.messages.first { it.id == id }

    @Test fun editingAQuestionCutsTheBranchAndSendsItsParent() = runTest {
        val b = Recording(); val c = controller(b)
        c.open(chat); advanceUntilIdle()
        assertTrue(c.startEdit(c.msg("a3")))
        assertEquals("a3", c.drafts.editing.value?.id)
        assertTrue(c.send("Shorter still"))
        // the edited question and what followed are gone from the screen; the new one replaces them
        assertEquals(listOf("a1", "a2"), c.state.value.conversation.messages.take(2).map { it.id })
        assertEquals(4, c.state.value.conversation.messages.size)
        assertNull(c.drafts.editing.value)
        advanceUntilIdle()
        assertEquals("a2", b.sent.single().parentId)
        assertNull(b.sent.single().replyTo)
    }

    @Test fun editingTheFirstQuestionSendsRoot() = runTest {
        val b = Recording(); val c = controller(b)
        c.open(chat); advanceUntilIdle()
        assertTrue(c.startEdit(c.msg("a1")))
        c.send("A name for a small bookshop"); advanceUntilIdle()
        assertEquals("root", b.sent.single().parentId)
    }

    @Test fun anEditCannotStartOnAnAnswerOrWithoutMessageActions() = runTest {
        val c = controller(Recording()); c.open(chat); advanceUntilIdle()
        assertFalse(c.startEdit(c.msg("a2")), "an answer is not edited")
        val plain = controller(FixtureChatBackend(pieceDelayMs = 0)); plain.open(chat); advanceUntilIdle()
        assertFalse(plain.messageActions)
        assertFalse(plain.startEdit(plain.msg("a3")))
        assertFalse(plain.startReply(plain.msg("a2")))
    }

    @Test fun aReplySendsTheQuotedIdAndShowsTheQuoteUntilTheReload() = runTest {
        val b = Recording(); val c = controller(b)
        c.open(chat); advanceUntilIdle()
        assertTrue(c.startReply(c.msg("a4")))
        val draft = c.drafts.reply.value!!
        assertEquals(chat, draft.conversationId)
        assertEquals("assistant", draft.quote.role)
        c.send("Why that one?")
        assertEquals("a4", c.state.value.conversation.messages.first { it.local && it.role == Role.USER }.replyTo?.id)
        assertNull(c.drafts.reply.value)
        advanceUntilIdle()
        assertEquals("a4", b.sent.single().replyTo)
        assertNull(b.sent.single().parentId)
    }

    @Test fun aReplyAndAnEditNeverMeet() = runTest {
        val c = controller(Recording()); c.open(chat); advanceUntilIdle()
        assertTrue(c.startEdit(c.msg("a3")))
        assertFalse(c.startReply(c.msg("a2")), "no reply while a question is being edited")
        c.drafts.cancelEdit()
        assertTrue(c.startReply(c.msg("a2")))
        assertTrue(c.startEdit(c.msg("a3")))
        assertNull(c.drafts.reply.value, "starting an edit drops the quote")
    }

    @Test fun aQuoteOfAnotherChatIsNotSent() = runTest {
        val b = Recording(); val c = controller(b)
        c.open(chat); advanceUntilIdle()
        c.conv._replyTo.value = io.github.enricof64.eri.chat.conversation.ConversationViewModel.ReplyDraft("another-chat", ReplyQuote.chipOf(c.msg("a2")))
        assertTrue(c.send("Hi")); advanceUntilIdle()
        assertNull(b.sent.single().replyTo)
        assertNull(c.drafts.reply.value, "a sent turn clears the draft either way")
    }

    @Test fun draftsAreDroppedWhenTheChatChanges() = runTest {
        val c = controller(Recording()); c.open(chat); advanceUntilIdle()
        c.startReply(c.msg("a2")); c.back()
        assertNull(c.drafts.reply.value)
        c.open(chat); advanceUntilIdle(); c.startEdit(c.msg("a3")); c.open("fx-trip")
        assertNull(c.drafts.editing.value)
        c.open(chat); advanceUntilIdle(); c.startEdit(c.msg("a3")); c.newChat()
        assertNull(c.drafts.editing.value)
    }

    @Test fun theSwitcherLoadsTheOtherBranchAndDropsADraftOfTheOldOne() = runTest {
        val c = controller(Recording()); c.open(chat); advanceUntilIdle()
        assertEquals(MessageSiblings(listOf("a1", "b1"), 0), c.msg("a1").siblings)
        c.startReply(c.msg("a2"))
        c.switchBranch("b1")
        assertTrue(c.state.value.conversation.busy, "the page is being replaced")
        advanceUntilIdle()
        val s = c.state.value.conversation
        assertFalse(s.busy)
        assertEquals(listOf("b1", "b2"), s.messages.map { it.id })
        assertEquals("2/2", s.messages.first().siblings?.label)
        assertNull(c.drafts.reply.value, "its message is on the other branch")
    }

    @Test fun aBranchSwitchIsRefusedWhileATurnRuns() = runTest {
        val c = controller(Recording()); c.open(chat); advanceUntilIdle()
        c.send("one more"); // a turn is running now
        c.switchBranch("b1"); advanceUntilIdle()
        assertTrue(c.state.value.conversation.messages.none { it.id == "b1" })
    }

    @Test fun aFailedBranchSwitchSaysWhyAndKeepsTheChat() = runTest {
        val c = controller(object : ChatBackend by FixtureChatBackend(pieceDelayMs = 0, filters = true) {
            override suspend fun switchBranch(id: String, messageId: String) = throw io.github.enricof64.eri.shared.net.BrainApiException(0, "network", "no route")
        })
        c.open(chat); advanceUntilIdle()
        c.switchBranch("b1"); advanceUntilIdle()
        val s = c.state.value.conversation
        assertFalse(s.busy)
        assertEquals("a1", s.messages.first().id)
        assertTrue(!s.error.isNullOrBlank())
        c.dismissError()
        assertNull(c.state.value.conversation.error)
    }

    @Test fun aQuoteTheServerDoesNotFindHandsTheTextBackWithAPreciseSentence() = runTest {
        val gone = ServerMessage.Error(code = MessageRules.ERROR_REPLY_NOT_FOUND, message = "raw server note")
        val c = controller(Recording(fail = gone), replyNotFound = "Reply not sent: the quoted message is gone.")
        c.open(chat); advanceUntilIdle()
        c.startReply(c.msg("a2"))
        c.send("Still there?"); advanceUntilIdle()
        assertEquals("Still there?", c.state.value.handBack)
        assertNull(c.drafts.reply.value)
        assertEquals("Reply not sent: the quoted message is gone.", c.state.value.conversation.messages.last().text)
    }

    @Test fun theRulesOfWhoCanBeEdited() {
        val chatState = ConversationState(conversation = HistoryConversation(id = "c"))
        val q = UiMessage("u1", Role.USER, "hi")
        assertTrue(MessageRules.canEdit(chatState, q))
        assertFalse(MessageRules.canEdit(chatState, q.copy(id = "local-u-1")), "not stored yet")
        assertFalse(MessageRules.canEdit(chatState, q.copy(role = Role.ASSISTANT)))
        assertFalse(MessageRules.canEdit(chatState, q.copy(kind = UiMessage.KIND_BACKGROUND_RESULT)))
        assertFalse(MessageRules.canEdit(chatState.copy(busy = true), q), "a turn is running")
        assertFalse(MessageRules.canEdit(chatState.copy(offlineCopy = true), q))
        assertFalse(MessageRules.canEdit(chatState.copy(conversation = HistoryConversation(id = "c", readOnly = true)), q))
        assertTrue(MessageRules.canSwitchBranch(chatState)); assertFalse(MessageRules.canSwitchBranch(chatState.copy(busy = true)))
        assertFalse(ConversationReducer.running(chatState))
        assertTrue(ReplyQuote.canReply(chatState, UiMessage("a1", Role.ASSISTANT, "x")))
    }
}
