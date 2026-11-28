package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.conversation.ConversationViewModel
import io.github.enricof64.eri.chat.data.AttachmentBytes
import io.github.enricof64.eri.chat.data.ConversationBus
import io.github.enricof64.eri.chat.data.InMemoryChatCache
import io.github.enricof64.eri.chat.temporary.TemporaryPhase
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.model.ServerMessage
import io.github.enricof64.eri.shared.net.AssistFrame
import io.github.enricof64.eri.shared.net.AssistTransport
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.receiveAsFlow
import kotlinx.coroutines.test.UnconfinedTestDispatcher
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.setMain
import kotlin.test.AfterTest
import kotlin.test.BeforeTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull
import kotlin.test.assertTrue

/**
 * SPEC §713 (C1-C3 of the inventory): a temporary chat opened from the chat's view model reaches NOTHING of it: not the
 * history source, the cache, the outbox, nor the chat on screen. Invented text only.
 */
@OptIn(ExperimentalCoroutinesApi::class)
class TemporaryChatIsolationTest {
    private val history = FakeHistory()
    private val cache = InMemoryChatCache()
    private val bus = ConversationBus()
    private val outbox = io.github.enricof64.eri.chat.conversation.MemoryOutboxStore()
    private val hellos = mutableListOf<ClientMessage.Hello>()
    private val sent = mutableListOf<ClientMessage>()

    @BeforeTest fun setUp() { Dispatchers.setMain(UnconfinedTestDispatcher()) }
    @AfterTest fun tearDown() { Dispatchers.resetMain() }

    private class Sock(val sent: MutableList<ClientMessage>) : AssistTransport {
        private val inbox = Channel<AssistFrame>(Channel.UNLIMITED)
        override val incoming: Flow<AssistFrame> = inbox.receiveAsFlow()
        override suspend fun send(message: ClientMessage) {
            sent += message
            if (message is ClientMessage.Hello) inbox.trySend(AssistFrame.Message(ServerMessage.Ready("s", ephemeral = true)))
            if (message is ClientMessage.Text) {
                inbox.trySend(AssistFrame.Message(ServerMessage.TextDone(message.turnId, "ok")))
                inbox.trySend(AssistFrame.Message(ServerMessage.Done(message.turnId)))
            }
        }
        override suspend fun sendAudio(pcm: ByteArray) = Unit
        override suspend fun close() { inbox.close() }
    }

    private fun vm() = ConversationViewModel(
        source = history, cache = cache, bus = bus,
        connect = { h -> hellos += h; Sock(sent).also { it.send(h) } },
        hello = { sid -> ClientMessage.Hello(deviceId = "d", appVersion = "t", tts = false, sessionId = sid, conversationId = "c-open") },
        readAttachment = { a -> AttachmentBytes(a.name, a.mime, ByteArray(0)) },
        reasoningModel = null,
        texts = ConversationViewModel.Texts("closed", "no actions", "offline"),
        describe = { it.message ?: "error" },
        outboxStore = outbox,
    )

    @Test fun a_temporary_chat_touches_no_store_of_the_chat() = runTest {
        val v = vm()
        val before = v.state.value
        val t = v.newTemporaryChat(UnconfinedTestDispatcher(testScheduler))
        t.open()
        assertEquals(TemporaryPhase.READY, t.state.value.phase)
        assertTrue(t.send("a private question"))
        assertEquals("ok", t.state.value.chat.messages.last().text)
        // what the server was told: temporary, and no id of anything stored
        val h = hellos.single()
        assertEquals(true, h.ephemeral); assertNull(h.conversationId); assertNull(h.sessionId)
        // and nothing else was reached
        assertTrue(history.created.isEmpty() && history.queries.isEmpty() && history.patches.isEmpty() && history.regenerations.isEmpty())
        assertTrue(cache.lists.isEmpty() && cache.pages.isEmpty())
        assertTrue(outbox.load().isEmpty())
        assertEquals(before, v.state.value)
        t.end()
        assertTrue(t.state.value.chat.messages.isEmpty())
        assertTrue(history.created.isEmpty() && cache.pages.isEmpty() && outbox.load().isEmpty())
    }

    @Test fun the_view_model_holds_it_and_ends_it_when_released() = runTest {
        val v = vm()
        v.startTemporaryChat()
        val t = v.temporary.value!!
        assertEquals(null, v.state.value.conversation)
        v.startTemporaryChat()                     // a second one ends the first
        assertEquals(io.github.enricof64.eri.chat.temporary.TemporaryEnd.USER, t.state.value.end)
        val second = v.temporary.value!!
        v.release()
        assertNull(v.temporary.value)
        assertEquals(io.github.enricof64.eri.chat.temporary.TemporaryPhase.ENDED, second.state.value.phase)
    }
}
