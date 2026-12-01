// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.conversation.ConversationEvent
import io.github.enricof64.eri.chat.conversation.ConversationViewModel
import io.github.enricof64.eri.chat.conversation.MemoryOutboxStore
import io.github.enricof64.eri.chat.conversation.Role
import io.github.enricof64.eri.chat.data.AttachmentBytes
import io.github.enricof64.eri.chat.data.ConversationBus
import io.github.enricof64.eri.chat.data.InMemoryChatCache
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.model.ServerMessage
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.launch
import kotlinx.coroutines.test.UnconfinedTestDispatcher
import kotlinx.coroutines.test.advanceTimeBy
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.setMain
import kotlin.test.AfterTest
import kotlin.test.BeforeTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** SPEC §350: «Rispondi» on the phone: the chip, `reply_to` in the WebSocket `text`, no quote offline / read-only, the tap on a quote. */
@OptIn(ExperimentalCoroutinesApi::class)
class ReplyViewModelTest {
    private val history = FakeHistory()
    private val outbox = MemoryOutboxStore()
    private val sockets = mutableListOf<FakeSocket>()
    private var socket = FakeSocket()

    @BeforeTest fun setUp() { Dispatchers.setMain(UnconfinedTestDispatcher()) }
    @AfterTest fun tearDown() { Dispatchers.resetMain() }

    private fun vm() = ConversationViewModel(
        source = history,
        cache = InMemoryChatCache(),
        bus = ConversationBus(),
        connect = { h -> socket.also { sockets += it; it.send(h) } },
        hello = { sid -> ClientMessage.Hello(deviceId = "d", appVersion = "t", tts = false, sessionId = sid) },
        readAttachment = { a -> AttachmentBytes(a.name, a.mime, ByteArray(1)) },
        reasoningModel = null,
        texts = ConversationViewModel.Texts("closed", "no actions", "offline", notDelivered = "not delivered", replyNotFound = "gone"),
        describe = { it.message ?: "error" },
        outboxStore = outbox,
    )

    private fun texts() = sockets.flatMap { it.sent }.filterIsInstance<ClientMessage.Text>()

    private fun chat(readOnly: Boolean = false, n: Int = 2) {
        history.conversations["c1"] = conv("c1", readOnly = readOnly)
        history.pages["c1"] = (1..n).map { i ->
            if (i % 2 == 1) msg("m$i", "user", "question $i", seq = i) else msg("m$i", "assistant", "answer $i", "m${i - 1}", seq = i)
        }
    }

    @Test fun theNextTurnCarriesReplyToAndTheChipClears() = runTest {
        chat()
        socket = FakeSocket().apply { autoAnswer = false }
        val v = vm()
        v.open("c1"); advanceUntilIdle()
        v.startReply(v.state.value.messages.first { it.id == "m2" })
        assertEquals("m2", v.replyTo.value?.quote?.id)
        assertEquals("answer 2", v.replyTo.value?.quote?.excerpt)
        v.send("and the right one?"); advanceUntilIdle()
        assertEquals("m2", texts().single().replyTo)
        assertNull(v.replyTo.value, "the chip goes with the turn")
        assertEquals("m2", v.state.value.messages.first { it.role == Role.USER && it.text.startsWith("and") }.replyTo?.id, "the bubble quotes it at once")
    }

    @Test fun xClearsTheQuoteAndNothingIsSent() = runTest {
        chat()
        val v = vm()
        v.open("c1"); advanceUntilIdle()
        v.startReply(v.state.value.messages.first())
        v.cancelReply()
        v.send("hello"); advanceUntilIdle()
        assertNull(texts().single().replyTo)
    }

    @Test fun noQuoteInAReadOnlyChatNorWhileEditingAndAnotherChatDropsIt() = runTest {
        chat(readOnly = true)
        val v = vm()
        v.open("c1"); advanceUntilIdle()
        v.startReply(v.state.value.messages.first())
        assertNull(v.replyTo.value)
        chat()
        history.conversations["c2"] = conv("c2")
        history.pages["c2"] = listOf(msg("x1", "user", "other", seq = 1))
        v.open("c1"); advanceUntilIdle()
        v.startReply(v.state.value.messages.first())
        v.startEdit(v.state.value.messages.first())
        assertNull(v.replyTo.value, "an edit replaces the quote")
        v.cancelEdit()
        v.startReply(v.state.value.messages.first { it.id == "m2" })
        v.open("c2"); advanceUntilIdle()
        assertNull(v.replyTo.value)
    }

    @Test fun aQuoteTheServerDoesNotFindClearsWithANoticeAndTheTextComesBack() = runTest {
        chat()
        socket = FakeSocket().apply {
            autoAnswer = false
            onText = { t -> emit(ServerMessage.Error(t.turnId, "history.reply_not_found", "not found")) }
        }
        val v = vm()
        val events = mutableListOf<ConversationEvent>()
        backgroundScope.launch(UnconfinedTestDispatcher(testScheduler)) { v.events.collect { events += it } }
        v.open("c1"); advanceUntilIdle()
        v.startReply(v.state.value.messages.first { it.id == "m2" })
        v.send("and the right one?"); advanceUntilIdle()
        assertNull(v.replyTo.value)
        assertTrue(events.any { it is ConversationEvent.Notice && it.text == "gone" }, events.toString())
        assertEquals("and the right one?", v.draft.value, "the text is back in the composer")
    }

    @Test fun tapOnAQuoteLoadsEarlierPagesThenFlashesFor1500ms() = runTest {
        chat(n = 130)
        val v = vm()
        v.open("c1"); advanceUntilIdle()
        assertTrue(v.state.value.messages.none { it.id == "m3" }, "the page shown does not reach it")
        var found = -1
        var missing = false
        v.revealQuoted("m3", { found = it }, { missing = true })
        advanceTimeBy(100)
        assertTrue(found >= 0 && !missing, "found=$found missing=$missing")
        assertEquals("m3", v.state.value.messages[found].id)
        assertEquals("m3", v.highlight.value)
        advanceTimeBy(1_600)
        assertNull(v.highlight.value)
    }

    @Test fun aQuoteNotOnThisBranchSaysSo() = runTest {
        chat()
        val v = vm()
        v.open("c1"); advanceUntilIdle()
        var missing = false
        v.revealQuoted("gone", { }, { missing = true })
        advanceUntilIdle()
        assertTrue(missing)
        assertNull(v.highlight.value)
    }

    @Test fun anOfflineStoredReplyIsSentAgainWithItsQuote() = runTest {
        chat()
        socket = FakeSocket().apply { autoAnswer = false }
        val v = vm()
        v.open("c1"); advanceUntilIdle()
        v.startReply(v.state.value.messages.first { it.id == "m2" })
        v.send("hmm"); advanceUntilIdle()
        assertEquals("m2", outbox.load().single().replyTo)
    }
}
