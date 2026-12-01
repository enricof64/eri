// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui

import io.github.enricof64.eri.chat.conversation.paidToConfirm
import io.github.enricof64.eri.chat.conversation.AskCards
import io.github.enricof64.eri.chat.conversation.AskDraft
import io.github.enricof64.eri.chat.conversation.Role
import io.github.enricof64.eri.chatui.composer.MemoryComposerPrefs
import io.github.enricof64.eri.shared.history.AskAnswer
import io.github.enricof64.eri.shared.history.ChatFeedback
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.net.AssistTransport
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.runTest
import kotlin.test.AfterTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** SPEC 391: the question card's answer, «Not right», export and second opinion in the shared controller. */
@OptIn(ExperimentalCoroutinesApi::class)
class ChatExtrasControllerTest {
    private val job = SupervisorJob()
    @AfterTest fun stop() { job.cancel() }

    private class Spy(val inner: FixtureChatBackend = FixtureChatBackend(pieceDelayMs = 0, filters = true)) : ChatBackend by inner {
        val sent = mutableListOf<ClientMessage.Text>()
        var exportFails = false
        override suspend fun connect(hello: ClientMessage.Hello): AssistTransport = inner.connect(hello).let { t ->
            object : AssistTransport by t {
                override suspend fun send(message: ClientMessage) { if (message is ClientMessage.Text) sent += message; t.send(message) }
            }
        }
        override suspend fun exportMarkdown(id: String): String = if (exportFails) throw IllegalStateException("server said no") else inner.exportMarkdown(id)
    }

    private fun TestScope.controller(b: ChatBackend) = ChatHost(
        backend = b, scope = CoroutineScope(StandardTestDispatcher(testScheduler) + job),
        hello = { ClientMessage.Hello(deviceId = "d", appVersion = "1") }, describe = { it.message ?: "failed" }, connectionLost = "lost",
        composerPrefs = MemoryComposerPrefs(), newTurnId = { "t1" },
    )

    private val askChat = FixtureChatBackend.FIXTURE_ASK_CHAT
    private val multiChat = FixtureChatBackend.FIXTURE_ASK_MULTI_CHAT

    @Test fun aQuickReplyChipSendsTheStructuredAnswerAndItsText() = runTest {
        val b = Spy(); val c = controller(b)
        advanceUntilIdle(); c.open(askChat); advanceUntilIdle()
        val card = c.state.value.conversation.messages.last()
        val ask = assertNotNull(card.ask)
        assertTrue(AskCards.answerable(c.state.value.conversation, card))
        assertTrue(c.answerAsk(ask, AskCards.pick(ask, 0, "Relaxed")))
        advanceUntilIdle()
        val sent = b.sent.single()
        assertEquals("Pace: Relaxed", sent.text)
        assertEquals(AskAnswer("ask_fx1", listOf(AskCards.answer(ask, AskCards.pick(ask, 0, "Relaxed")).answers.single())), sent.askAnswer)
        assertNull(sent.replyTo)
        // the reply lands under the card, which is then read-only and shows the chosen chip
        val messages = c.state.value.conversation.messages
        assertEquals(Role.USER, messages[messages.indexOfFirst { it.ask != null } + 1].role)
        assertFalse(AskCards.answerable(c.state.value.conversation, messages.first { it.ask != null }))
    }

    @Test fun twoQuestionsAreAnsweredInOnePage() = runTest {
        val b = Spy(); val c = controller(b)
        advanceUntilIdle(); c.open(multiChat); advanceUntilIdle()
        val ask = assertNotNull(c.state.value.conversation.messages.last().ask)
        var d = AskCards.toggle(ask, AskDraft(), 0, "Relaxed")
        d = AskCards.toggle(ask, AskCards.next(ask, d), 1, "Food")
        d = AskCards.toggle(ask, d, 1, "Views")
        d = AskCards.setOther(d, 1, "Old streets")
        assertTrue(AskCards.canSend(ask, d))
        assertTrue(c.answerAsk(ask, d)); advanceUntilIdle()
        assertEquals("Pace: Relaxed\nInterests: Food, Views, Old streets", b.sent.single().text)
        assertEquals(listOf("Relaxed"), b.sent.single().askAnswer?.answers?.first()?.selected)
    }

    @Test fun aCardThatIsNoLongerTheLastMessageCannotBeAnswered() = runTest {
        val b = Spy(); val c = controller(b)
        advanceUntilIdle(); c.open(askChat); advanceUntilIdle()
        val ask = assertNotNull(c.state.value.conversation.messages.last().ask)
        assertTrue(c.send("never mind, something else")); advanceUntilIdle()
        assertFalse(c.answerAsk(ask, AskCards.pick(ask, 0, "Busy")))
        assertEquals(1, b.sent.size)
        assertNull(b.sent.single().askAnswer)
    }

    @Test fun feedbackIsOnlyOfferedWhereTheHostHasMessageActions() = runTest {
        val c = controller(Spy()); advanceUntilIdle(); c.open("fx-long"); advanceUntilIdle()
        assertTrue(c.canReport(c.state.value.conversation.messages.last()))
        val plain = controller(FixtureChatBackend(pieceDelayMs = 0)); advanceUntilIdle(); plain.open("fx-long"); advanceUntilIdle()
        assertFalse(plain.canReport(plain.state.value.conversation.messages.last()))
        assertFalse(plain.canExport)
        assertTrue(plain.secondOpinionModels().isEmpty())
    }

    @Test fun aReportIsSentWithACleanNoteAndReadBack() = runTest {
        val c = controller(Spy()); advanceUntilIdle(); c.open("fx-long"); advanceUntilIdle()
        val mid = c.state.value.conversation.messages.last().id
        var first: ChatFeedback? = null; var err: String? = "unset"
        c.loadFeedback(mid) { f, e -> first = f; err = e }; advanceUntilIdle()
        assertNull(first); assertNull(err)
        var sent: ChatFeedback? = null
        c.sendFeedback(mid, "  the value   is wrong\n") { f, e -> sent = f; err = e }; advanceUntilIdle()
        assertNull(err)
        assertEquals("the value is wrong", sent?.note)
        var again: ChatFeedback? = null
        c.loadFeedback(mid) { f, _ -> again = f }; advanceUntilIdle()
        assertEquals(sent?.id, again?.id)
    }

    @Test fun exportGivesTheMarkdownOrALineAboutWhyNot() = runTest {
        val b = Spy(); val c = controller(b)
        advanceUntilIdle(); c.open("fx-long"); advanceUntilIdle()
        assertTrue(c.canExport)
        val md = assertNotNull(c.exportMarkdown())
        assertTrue(md.startsWith("# Kotlin example and checklist"))
        assertTrue(md.contains("**You**"))
        b.exportFails = true
        assertNull(c.exportMarkdown())
        assertEquals("server said no", c.state.value.conversation.error)
    }

    @Test fun aSecondOpinionAsksFirstThenJoinsTheChat() = runTest {
        val b = Spy(); val c = controller(b)
        advanceUntilIdle(); c.open("fx-long"); advanceUntilIdle()
        assertEquals(listOf("api-large"), c.secondOpinionModels().map { it.id }, "only paid and available models")
        val before = c.state.value.conversation.messages.size
        c.askSecondOpinion("api-large")
        val ask = assertNotNull(c.modelChoice.value.confirm)
        assertTrue(ask.secondOpinion)
        assertEquals(before, c.state.value.conversation.messages.size, "nothing is asked before the person says yes")
        c.confirmPaid(); advanceUntilIdle()
        assertNull(c.modelChoice.value.confirm)
        val last = c.state.value.conversation.messages.last()
        assertEquals(before + 1, c.state.value.conversation.messages.size)
        assertTrue(last.text.startsWith("Second opinion"))
        assertFalse(c.state.value.conversation.busy)
        // this chat's own model is untouched, so the paid confirmation of a turn on it is still to come
        assertNull(c.modelChoice.value.selected)
        c.conv.selectModel("api-large")
        assertNotNull(c.conv.paidToConfirm())
    }

    @Test fun cancellingTheConfirmationAsksNothing() = runTest {
        val c = controller(Spy()); advanceUntilIdle(); c.open("fx-long"); advanceUntilIdle()
        val before = c.state.value.conversation.messages.size
        c.askSecondOpinion("api-large")
        c.dismissPaid(); advanceUntilIdle()
        assertEquals(before, c.state.value.conversation.messages.size)
        c.askSecondOpinion("api-nokey")
        assertNull(c.modelChoice.value.confirm, "an unavailable model is never offered")
    }

    @Test fun noSecondOpinionInAReadOnlyChat() = runTest {
        val c = controller(Spy()); advanceUntilIdle(); c.open("fx-shared"); advanceUntilIdle()
        assertTrue(c.state.value.conversation.conversation?.readOnly == true)
        assertTrue(c.state.value.conversation.messages.isNotEmpty())
        assertTrue(c.secondOpinionModels().isEmpty(), "a shared, read-only chat offers no second opinion")
        c.askSecondOpinion("api-large")
        assertNull(c.modelChoice.value.confirm)
    }
}
