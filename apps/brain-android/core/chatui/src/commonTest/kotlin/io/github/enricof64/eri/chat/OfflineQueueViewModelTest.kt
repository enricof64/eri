// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.conversation.ConversationViewModel
import io.github.enricof64.eri.chat.conversation.OfflineQueue
import io.github.enricof64.eri.chat.conversation.UiMessage
import io.github.enricof64.eri.chat.data.AttachmentBytes
import io.github.enricof64.eri.chat.data.ConversationBus
import io.github.enricof64.eri.chat.data.InMemoryChatCache
import io.github.enricof64.eri.chatui.offline.PendingMessage
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.net.BrainApiException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.test.UnconfinedTestDispatcher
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

private class RecordingQueue(reachable: Boolean? = null) : OfflineQueue {
    val log = mutableListOf<String>()
    val held = mutableListOf<PendingMessage>()
    override val pending: StateFlow<List<PendingMessage>> = MutableStateFlow(emptyList())
    override val reachable = MutableStateFlow(reachable)
    override fun noteReachable(ok: Boolean) { reachable.value = ok; log += "reachable=$ok" }
    override fun live(m: PendingMessage) { log += "live:${m.text}" }
    override fun settled(turnId: String) { log += "settled" }
    override fun adopt(turnId: String, conversationId: String) { log += "adopt:$conversationId" }
    override fun reconcile(conversationId: String, messages: List<UiMessage>) { log += "reconcile:$conversationId" }
    override fun hasWaiting(conversationId: String?, draftKey: String?) = held.isNotEmpty()
    override fun queue(m: PendingMessage) { held += m; log += "queued:${m.text}" }
    override fun queue(m: PendingMessage, sent: Boolean, cause: Throwable) { held += m; log += "queued-after-try:${m.text}:sent=$sent" }
    override fun cancel(turnId: String): String? = null
    override fun retry(turnId: String) {}
    override fun flushNow() {}
}

@OptIn(ExperimentalCoroutinesApi::class)
class OfflineQueueViewModelTest {
    private val history = FakeHistory()
    private val sockets = mutableListOf<FakeSocket>()
    private var nextSocket: () -> FakeSocket = { FakeSocket() }

    @BeforeTest fun setUp() { Dispatchers.setMain(UnconfinedTestDispatcher()) }
    @AfterTest fun tearDown() { Dispatchers.resetMain() }

    private fun vm(queue: OfflineQueue?) = ConversationViewModel(
        source = history,
        cache = InMemoryChatCache(),
        bus = ConversationBus(),
        connect = { h -> nextSocket().also { sockets += it; it.send(h) } },
        hello = { sid -> ClientMessage.Hello(deviceId = "d", appVersion = "t", tts = false, sessionId = sid) },
        readAttachment = { a -> AttachmentBytes(a.name, a.mime, ByteArray(1)) },
        reasoningModel = null,
        texts = ConversationViewModel.Texts("closed", "no actions", "offline", notDelivered = "not delivered"),
        describe = { it.message ?: "error" },
        offlineQueue = queue,
    )

    private fun texts() = sockets.flatMap { it.sent }.filterIsInstance<ClientMessage.Text>()

    @Test fun aServerKnownToBeDownQueuesTheMessageWithoutTryingOrDrawingABubble() = runTest {
        history.conversations["c1"] = conv("c1")
        val q = RecordingQueue()
        val v = vm(q)
        v.open("c1")
        advanceUntilIdle()
        q.noteReachable(false)   // a later call failed (opening the chat had answered)
        assertTrue(v.send("is one probe broken?"))
        advanceUntilIdle()
        assertEquals(listOf("is one probe broken?"), q.held.map { it.text })
        assertEquals("c1", q.held.single().conversationId)
        assertTrue(texts().isEmpty(), "no attempt")
        assertTrue(v.state.value.messages.none { it.text == "is one probe broken?" }, "the queue draws it")
        assertNull(v.draft.value)
    }

    @Test fun aServerThatCannotBeReachedAtSendTimeQueuesAndTakesTheBubbleBack() = runTest {
        history.conversations["c1"] = conv("c1")
        val q = RecordingQueue()
        val v = vm(q)
        v.open("c1")
        advanceUntilIdle()
        nextSocket = { throw BrainApiException(0, "network", "unreachable") }
        v.send("is one probe broken?")
        advanceUntilIdle()
        assertTrue("live:is one probe broken?" in q.log)
        assertTrue("queued-after-try:is one probe broken?:sent=false" in q.log, q.log.toString())
        assertEquals(false, q.reachable.value)
        assertTrue(v.state.value.messages.none { it.text == "is one probe broken?" })
        assertFalse(v.state.value.busy)
        assertNull(v.draft.value, "queued, not handed back")
    }

    @Test fun aNewChatQueuesUnderItsDraftKeyAndCreateRequest() = runTest {
        val q = RecordingQueue(reachable = false)
        val v = vm(q)
        v.newChat()
        v.send("hello")
        val m = q.held.single()
        assertNull(m.conversationId)
        assertTrue(m.draftKey != null)
        assertTrue(m.create != null)
    }

    @Test fun aMessageThatGoesThroughIsLiveThenSettled() = runTest {
        history.conversations["c1"] = conv("c1")
        val q = RecordingQueue(reachable = true)
        val v = vm(q)
        v.open("c1")
        advanceUntilIdle()
        v.send("hi")
        advanceUntilIdle()
        assertEquals(1, texts().size)
        assertTrue(q.log.indexOf("live:hi") < q.log.indexOf("adopt:c1"))
        assertTrue("settled" in q.log)
        assertTrue(q.held.isEmpty())
    }

    @Test fun theOfflineCopyOfAChatTakesNewMessagesIntoTheQueue() = runTest {
        history.conversations["c1"] = conv("c1")
        val q = RecordingQueue()
        val v = vm(q)
        v.open("c1")
        advanceUntilIdle()
        v._state.update { it.copy(offlineCopy = true) }
        assertTrue(v.send("written on a plane"))
        assertEquals(listOf("written on a plane"), q.held.map { it.text })
    }

    @Test fun withoutAQueueAnOfflineCopyStillRefuses() = runTest {
        history.conversations["c1"] = conv("c1")
        val v = vm(null)
        v.open("c1")
        advanceUntilIdle()
        v._state.update { it.copy(offlineCopy = true) }
        assertEquals(false, v.send("written on a plane"))
    }

    private fun assertFalse(b: Boolean, msg: String? = null) = assertEquals(false, b, msg)
}
