// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.conversation.AskCards
import io.github.enricof64.eri.chat.conversation.AskDraft
import io.github.enricof64.eri.chat.conversation.ChatModelSource
import io.github.enricof64.eri.chat.conversation.ConversationViewModel
import io.github.enricof64.eri.chat.conversation.OfflineQueue
import io.github.enricof64.eri.chat.conversation.UiMessage
import io.github.enricof64.eri.chat.data.AttachmentBytes
import io.github.enricof64.eri.chat.data.ConversationBus
import io.github.enricof64.eri.chat.data.InMemoryChatCache
import io.github.enricof64.eri.chat.data.KvChatPrefsStore
import io.github.enricof64.eri.chat.data.KvOutboxStore
import io.github.enricof64.eri.chat.data.PendingAttachment
import io.github.enricof64.eri.chatui.offline.PendingMessage
import io.github.enricof64.eri.shared.history.AskOption
import io.github.enricof64.eri.shared.history.AskQuestion
import io.github.enricof64.eri.shared.history.AskRequest
import io.github.enricof64.eri.shared.history.ImageModelInfo
import io.github.enricof64.eri.shared.history.ImageModelOffer
import io.github.enricof64.eri.shared.history.PaidUsage
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.profile.InMemoryKeyValueStorage
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.test.UnconfinedTestDispatcher
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.setMain
import kotlin.test.AfterTest
import kotlin.test.BeforeTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNotNull
import kotlin.test.assertTrue

private class AcceptingQueue : OfflineQueue {
    val held = mutableListOf<PendingMessage>()
    val live = mutableListOf<String>()
    override val pending: StateFlow<List<PendingMessage>> = MutableStateFlow(emptyList())
    override val reachable = MutableStateFlow<Boolean?>(true)
    override fun noteReachable(ok: Boolean) { reachable.value = ok }
    override fun live(m: PendingMessage) { live += m.text }
    override fun settled(turnId: String) {}
    override fun adopt(turnId: String, conversationId: String) {}
    override fun reconcile(conversationId: String, messages: List<UiMessage>) {}
    override fun hasWaiting(conversationId: String?, draftKey: String?) = held.isNotEmpty()
    override fun queue(m: PendingMessage) { held += m }
    override fun queue(m: PendingMessage, sent: Boolean, cause: Throwable) { held += m }
    override fun cancel(turnId: String): String? = null
    override fun retry(turnId: String) {}
    override fun flushNow() {}
}

/**
 * SPEC §714: with the offline queue on (iOS), what the queue cannot keep — a message with a file, an edit, the answer to a
 * question card, a picture request — still goes in the persistent outbox, so an app killed after sending does not lose it;
 * what the queue keeps is not kept twice. Invented text only.
 */
@OptIn(ExperimentalCoroutinesApi::class)
class OfflineOutboxViewModelTest {
    private val history = FakeHistory()
    private val sockets = mutableListOf<FakeSocket>()
    private var nextSocket: () -> FakeSocket = { FakeSocket().apply { autoAnswer = false } }
    private val storage = InMemoryKeyValueStorage()
    private val offer = ImageModelOffer(true, "local-image", listOf(ImageModelInfo("local-image", "local-image", paid = false, isDefault = true)))

    @BeforeTest fun setUp() { Dispatchers.setMain(UnconfinedTestDispatcher()) }
    @AfterTest fun tearDown() { Dispatchers.resetMain() }

    private val source = object : ChatModelSource {
        override suspend fun chatModels() = emptyList<io.github.enricof64.eri.shared.history.CodeModelInfo>()
        override suspend fun imageModels() = offer
        override suspend fun paidUsage(conversationId: String) = PaidUsage()
    }

    private fun vm(queue: OfflineQueue?, store: KvOutboxStore = KvOutboxStore(storage, "p1"), now: () -> Long = { 1_000L }) = ConversationViewModel(
        source = history, cache = InMemoryChatCache(), bus = ConversationBus(),
        connect = { h -> nextSocket().also { sockets += it; it.send(h) } },
        hello = { sid -> ClientMessage.Hello(deviceId = "d", appVersion = "t", tts = false, sessionId = sid) },
        readAttachment = { a -> AttachmentBytes(a.name, a.mime, ByteArray(1)) },
        reasoningModel = null,
        texts = ConversationViewModel.Texts("closed", "no actions", "offline", notDelivered = "not delivered"),
        describe = { it.message ?: "error" },
        offlineQueue = queue, outboxStore = store, models = source, nowMs = now,
        chatPrefsStore = KvChatPrefsStore(storage, "p1"),
    )

    private fun outbox() = KvOutboxStore(storage, "p1").load()
    private fun texts() = sockets.flatMap { it.sent }.filterIsInstance<ClientMessage.Text>()

    private fun open(q: OfflineQueue?, now: () -> Long = { 1_000L }): ConversationViewModel {
        history.conversations["c1"] = conv("c1")
        history.pages["c1"] = listOf(msg("u1", "user", "first", seq = 1), msg("a1", "assistant", "one", "u1", seq = 2))
        return vm(q, now = now).also { it.open("c1") }
    }

    @Test fun aFileMessageWithAQueueIsInTheOutboxNotInTheQueue() = runTest {
        val q = AcceptingQueue()
        val v = open(q)
        v.addAttachments(listOf(PendingAttachment("a", "file:///x.pdf", "x.pdf", "application/pdf", 3)))
        v.send("here is the file")
        advanceUntilIdle()
        val e = outbox().single()
        assertEquals("here is the file", e.text)
        assertTrue(e.hadFiles)
        assertEquals(e.turnId, texts().single().turnId)
        assertTrue(q.live.isEmpty() && q.held.isEmpty(), "the queue keeps nothing of it")
    }

    @Test fun anEditWithAQueueIsInTheOutbox() = runTest {
        val q = AcceptingQueue()
        val v = open(q)
        v.startEdit(v.state.value.messages.first { it.id == "u1" })
        v.send("first, rephrased")
        advanceUntilIdle()
        assertEquals("first, rephrased", outbox().single().text)
        assertEquals("root", outbox().single().parentId)
        assertTrue(q.live.isEmpty())
    }

    @Test fun theAnswerToACardWithAQueueIsInTheOutbox() = runTest {
        val ask = AskRequest("ask_1", listOf(AskQuestion("Size", "Which size?", listOf(AskOption("S"), AskOption("L")), allowOther = false)))
        history.conversations["c1"] = conv("c1")
        history.pages["c1"] = listOf(msg("u1", "user", "a shirt", seq = 1), msg("a1", "assistant", "One question", "u1", seq = 2).copy(ask = ask))
        val q = AcceptingQueue()
        val v = vm(q)
        v.open("c1")
        assertTrue(v.answerAsk(ask, AskCards.toggle(ask, AskDraft(), 0, "L")))
        advanceUntilIdle()
        val e = outbox().single()
        assertEquals("ask_1", e.askAnswer?.askId)
        assertTrue(q.live.isEmpty())
    }

    @Test fun aPictureRequestWithAQueueIsInTheOutbox() = runTest {
        val q = AcceptingQueue()
        val v = open(q)
        v.loadImageModels(); advanceUntilIdle()
        v.setImageMode(true)
        v.send("a lighthouse at dusk")
        advanceUntilIdle()
        assertEquals("local-image", outbox().single().imageModel)
        assertTrue(q.live.isEmpty())
    }

    @Test fun aPlainMessageWithAQueueIsOnlyInTheQueue() = runTest {
        val q = AcceptingQueue()
        val v = open(q)
        v.send("just a question")
        advanceUntilIdle()
        assertEquals(listOf("just a question"), q.live)
        assertTrue(outbox().isEmpty(), "kept once, by the queue")
    }

    @Test fun withoutAQueueEverythingIsInTheOutboxAsBefore() = runTest {
        val v = open(null)
        v.send("just a question")
        advanceUntilIdle()
        assertEquals("just a question", outbox().single().text)
    }

    @Test fun aFileMessageThatCannotLeaveLeavesNoOutboxAndGivesTheFilesBack() = runTest {
        val q = AcceptingQueue()
        val v = open(q)
        nextSocket = { throw BrainApiException(0, "network", "unreachable") }
        v.addAttachments(listOf(PendingAttachment("a", "file:///x.pdf", "x.pdf", "application/pdf", 3)))
        v.send("here is the file")
        advanceUntilIdle()
        assertTrue(outbox().isEmpty())
        assertEquals(1, v.attachments.value.size, "the files are back in the composer")
        assertEquals("here is the file", v.draft.value, "the text too")
    }

    @Test fun anAppKilledAfterAnEditSendsItAgainOnTheNextOpenWithTheSameTurn() = runTest {
        val q = AcceptingQueue()
        val v = open(q)
        v.startEdit(v.state.value.messages.first { it.id == "u1" })
        v.send("first, rephrased")
        advanceUntilIdle()
        val turn = outbox().single().turnId
        // the app dies here; the server never stored it. A new process, the same device storage.
        sockets.clear()
        nextSocket = { FakeSocket().apply { autoAnswer = false } }
        val again = vm(AcceptingQueue(), now = { 2_000L })
        again.open("c1")
        advanceUntilIdle()
        val resent = texts().single()
        assertEquals(turn, resent.turnId)
        assertEquals("first, rephrased", resent.text)
        assertEquals("root", resent.parentId)
        assertEquals(2, outbox().single().attempts)
    }

    @Test fun anAppKilledAfterAFileMessageHandsTheTextBack() = runTest {
        val q = AcceptingQueue()
        val v = open(q)
        v.addAttachments(listOf(PendingAttachment("a", "file:///x.pdf", "x.pdf", "application/pdf", 3)))
        v.send("here is the file")
        advanceUntilIdle()
        sockets.clear()
        val again = vm(AcceptingQueue(), now = { 2_000L })
        again.open("c1")
        advanceUntilIdle()
        assertTrue(texts().isEmpty(), "a file is never sent again by itself")
        assertEquals("here is the file", again.draft.value)
        assertTrue(outbox().isEmpty())
    }

    @Test fun theStoresHaveKeysOfTheirOwn() {
        KvOutboxStore(storage, "p1").save(listOf(io.github.enricof64.eri.chat.conversation.OutboxEntry("t", "c1", "x")))
        KvChatPrefsStore(storage, "p1").setShowThinking(false)
        assertNotNull(storage.getString("chat-outbox-p1"))
        assertNotNull(storage.getString("chat-prefs-show-thinking-p1"))
    }
}
