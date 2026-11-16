package io.github.enricof64.eri.chatui

import io.github.enricof64.eri.chat.conversation.Role
import io.github.enricof64.eri.shared.history.ConversationPage
import io.github.enricof64.eri.shared.history.HistoryConversation
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.net.AssistTransport
import io.github.enricof64.eri.shared.net.BrainApiException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlin.test.AfterTest
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue

@OptIn(ExperimentalCoroutinesApi::class)
class ChatControllerTest {
    private val job = SupervisorJob()
    private val TestScope.scope get() = CoroutineScope(StandardTestDispatcher(testScheduler) + job)
    @AfterTest fun stop() { job.cancel() }

    /**
     * A controller on its own scope over the test scheduler. (`backgroundScope` would not do: `advanceUntilIdle` stops
     * when only background tasks are left, so the controller's jobs would never run.)
     */
    private fun TestScope.controller(backend: ChatBackend, ids: Iterator<String> = generateSequence(1) { it + 1 }.map { "t$it" }.iterator()) =
        ChatController(
            backend = backend,
            scope = scope,
            hello = { ClientMessage.Hello(deviceId = "dev", appVersion = "1") },
            describe = { it.message ?: "failed" },
            connectionLost = "lost",
            newTurnId = { ids.next() },
        )

    @Test fun listLoadsTheChats() = runTest {
        val c = controller(FixtureChatBackend(pieceDelayMs = 0))
        c.refreshList()
        advanceUntilIdle()
        val list = c.state.value.list
        assertTrue(list.loaded, "list=$list")
        assertEquals(FixtureChatBackend.FIXTURE_CHATS.map { it.id }, list.items.map { it.id })
        assertNull(list.error)
    }

    @Test fun searchNarrowsTheListAndABlankQueryRestoresIt() = runTest {
        val c = controller(FixtureChatBackend(pieceDelayMs = 0))
        c.refreshList()
        advanceUntilIdle()
        val all = c.state.value.list.items.size
        val word = FixtureChatBackend.FIXTURE_CHATS.first().title.split(" ").first()
        c.search(word)
        assertTrue(c.state.value.list.searching)
        advanceUntilIdle()
        val found = c.state.value.list
        assertFalse(found.searching)
        assertTrue(found.items.isNotEmpty() && found.items.size <= all, "found=${found.items.size} all=$all")
        c.search("")
        advanceUntilIdle()
        assertEquals(all, c.state.value.list.items.size)
        c.search("zzzz-no-such-chat")
        advanceUntilIdle()
        assertTrue(c.state.value.list.items.isEmpty())
    }

    @Test fun anUnreachableServerIsOfflineNotJustAnError() = runTest {
        val c = controller(object : FixtureLike() {
            override suspend fun conversations(): List<HistoryConversation> = throw BrainApiException(0, "network", "no route")
        })
        c.refreshList()
        advanceUntilIdle()
        val list = c.state.value.list
        assertTrue(list.offline)
        assertEquals("no route", list.error)
        assertFalse(list.loaded)
    }

    @Test fun openingAChatShowsItsMessages() = runTest {
        val c = controller(FixtureChatBackend(pieceDelayMs = 0))
        c.open(FixtureChatBackend.FIXTURE_LONG_CHAT)
        advanceUntilIdle()
        val s = c.state.value
        assertTrue(s.open)
        assertEquals(listOf(Role.USER, Role.ASSISTANT), s.conversation.messages.map { it.role })
        assertEquals(FixtureChatBackend.FIXTURE_ANSWER, s.conversation.messages.last().text)
    }

    @Test fun aNewChatStreamsTheAnswerAndEndsIdle() = runTest {
        val c = controller(FixtureChatBackend(pieceDelayMs = 0))
        c.newChat()
        assertTrue(c.send("  hello  "))
        advanceUntilIdle()
        val s = c.state.value.conversation
        assertFalse(s.busy)
        assertNotNull(s.conversation, "the chat was created on the first message")
        assertEquals("hello", s.messages.first().text)
        assertEquals(FixtureChatBackend.FIXTURE_ANSWER, s.messages.last().text)
        assertFalse(s.messages.last().streaming)
    }

    @Test fun aBlankOrBusySendIsRefused() = runTest {
        val c = controller(FixtureChatBackend(pieceDelayMs = 50))
        c.newChat()
        assertFalse(c.send("   "))
        assertTrue(c.send("one"))
        assertFalse(c.send("two"), "a turn is already running")
    }

    @Test fun aMessageThatCannotBeSentGoesBackToTheComposer() = runTest {
        val c = controller(object : FixtureLike() {
            override suspend fun connect(hello: ClientMessage.Hello): AssistTransport = throw BrainApiException(0, "network", "down")
        })
        c.newChat()
        assertTrue(c.send("please"))
        advanceUntilIdle()
        val s = c.state.value
        assertEquals("please", s.handBack)
        assertFalse(s.conversation.busy)
        assertTrue(s.conversation.messages.last().isError)
        c.handBackConsumed()
        assertNull(c.state.value.handBack)
    }

    @Test fun backReturnsToTheList() = runTest {
        val c = controller(FixtureChatBackend(pieceDelayMs = 0))
        c.open("fx-trip")
        advanceUntilIdle()
        c.back()
        advanceUntilIdle()
        assertFalse(c.state.value.open)
        assertTrue(c.state.value.list.loaded)
    }

    /** The fixture with the methods a test overrides. */
    private open class FixtureLike : ChatBackend {
        private val inner = FixtureChatBackend(pieceDelayMs = 0)
        override suspend fun conversations() = inner.conversations()
        override suspend fun page(id: String): ConversationPage = inner.page(id)
        override suspend fun create() = inner.create()
        override suspend fun connect(hello: ClientMessage.Hello): AssistTransport = inner.connect(hello)
    }
}
