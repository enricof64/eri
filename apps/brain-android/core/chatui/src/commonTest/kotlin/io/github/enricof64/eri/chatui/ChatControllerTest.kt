// SPDX-License-Identifier: AGPL-3.0-only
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
        ChatHost(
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

    @Test fun pinRenameArchiveAndDeleteEditTheListAndTheBackend() = runTest {
        val c = controller(FixtureChatBackend(pieceDelayMs = 0))
        c.refreshList(); advanceUntilIdle()
        val first = c.state.value.list.items.first { it.id == "fx-trip" }
        c.pin(first); advanceUntilIdle()
        assertTrue(c.state.value.list.items.first().pinned); assertEquals("fx-trip", c.state.value.list.items.first().id)   // pinned on top
        c.refreshList(); advanceUntilIdle()
        assertTrue(c.state.value.list.items.first { it.id == "fx-trip" }.pinned)          // the backend kept it
        c.rename(first, "  Hiking  "); advanceUntilIdle()
        assertEquals("Hiking", c.state.value.list.items.first { it.id == "fx-trip" }.title)
        c.archive(first); advanceUntilIdle()
        assertTrue(c.state.value.list.items.none { it.id == "fx-trip" })
        val bills = c.state.value.list.items.first { it.id == "fx-bills" }
        c.delete(bills); advanceUntilIdle()
        c.refreshList(); advanceUntilIdle()
        assertTrue(c.state.value.list.items.none { it.id == "fx-bills" })
    }

    @Test fun aFailedListActionPutsTheListBackWithAShortMessage() = runTest {
        val backend = object : FixtureLike() {
            override suspend fun patch(id: String, patch: io.github.enricof64.eri.shared.history.ConversationPatch): HistoryConversation =
                throw BrainApiException(0, "network", "raw")
        }
        val c = ChatHost(backend, scope, { ClientMessage.Hello(deviceId = "d", appVersion = "1") }, { "OFFLINE" }, "lost")
        c.refreshList(); advanceUntilIdle()
        c.pin(c.state.value.list.items.first { it.id == "fx-trip" }); advanceUntilIdle()
        assertEquals("OFFLINE", c.state.value.list.actionError)
        assertFalse(c.state.value.list.items.first { it.id == "fx-trip" }.pinned)
    }

    @Test fun regenerateReplacesTheLastAnswerFromTheStoredPage() = runTest {
        val c = controller(FixtureChatBackend(pieceDelayMs = 0))
        c.open(FixtureChatBackend.FIXTURE_LONG_CHAT); advanceUntilIdle()
        val last = c.state.value.conversation.messages.last()
        c.regenerate(last); advanceUntilIdle()
        val after = c.state.value.conversation
        assertFalse(after.busy); assertTrue(after.messages.last().text.startsWith("Here is another take"))
        assertFalse(after.messages.any { it.streaming })
    }

    @Test fun failuresAreShortLocalisedSentencesNeverTheRawText() {
        fun d(e: Throwable) = ChatErrors.describe(e, "AUTH", "OFFLINE", "SERVER", "GENERIC")
        assertEquals("AUTH", d(BrainApiException(401, "x", "raw")))
        assertEquals("OFFLINE", d(BrainApiException(0, "network", "Unable to resolve host 10.0.0.1")))
        assertEquals("SERVER", d(BrainApiException(502, "http_502", "<html>Bad gateway</html>")))
        assertEquals("GENERIC", d(BrainApiException(400, "decode", "Unexpected response format: x")))
        assertEquals("GENERIC", d(IllegalStateException("kotlinx.serialization.SerializationException ...")))
    }

    @Test fun theHelloDeclaresMailCardsOnlyWhenTheScreenDrawsThem() = runTest {
        val seen = mutableListOf<ClientMessage.Hello>()
        val backend = object : FixtureLike() {
            override suspend fun connect(hello: ClientMessage.Hello): AssistTransport { seen += hello; return super.connect(hello) }
        }
        val reg = io.github.enricof64.eri.chatui.mailcard.MailCardRegistry({ backend.mailCards() }, { 0L }, io.github.enricof64.eri.chatui.mailcard.MailCardStrings.english())
        val withCards = ChatHost(backend, scope, { ClientMessage.Hello(deviceId = "d", appVersion = "1") }, { "e" }, "lost", mailCards = reg, newTurnId = { "tA" })
        withCards.newChat(); withCards.send("hi"); advanceUntilIdle()
        assertEquals(listOf("mail"), seen.single().cards); assertEquals("chat", seen.single().client)
        seen.clear()
        val withSecret = ChatHost(backend, scope, { ClientMessage.Hello(deviceId = "d", appVersion = "1") }, { "e" }, "lost", mailCards = reg,
            secretCards = io.github.enricof64.eri.chatui.secretcard.SecretCardRegistry { backend.secretCards() }, newTurnId = { "tB" })
        withSecret.newChat(); withSecret.send("hi"); advanceUntilIdle()
        assertEquals(listOf("mail", "secret"), seen.single().cards)       // brain-assist SPEC §838: declared only when this host draws the secure card
        seen.clear()
        val without = controller(backend)
        without.newChat(); without.send("hi"); advanceUntilIdle()
        assertNull(seen.single().cards)
    }

    @Test fun theFixtureChatHasACardThatLoadsAndSendsThroughTheRegistry() = runTest {
        val backend = FixtureChatBackend(pieceDelayMs = 0)
        val page = backend.page(FixtureChatBackend.FIXTURE_MAIL_CHAT)
        val ref = page.messages.last().mailCard
        assertNotNull(ref); assertTrue(ref.valid)
        val reg = io.github.enricof64.eri.chatui.mailcard.MailCardRegistry({ backend.mailCards() }, { 0L }, io.github.enricof64.eri.chatui.mailcard.MailCardStrings.english())
        reg.ensure(ref)
        val ready = reg.slot(ref.id) as io.github.enricof64.eri.chatui.mailcard.MailCardSlot.Ready
        ready.controller.send()
        assertEquals(io.github.enricof64.eri.chatui.mailcard.MailCardPhase.SENDING, ready.controller.state.phase)
    }

    /** The fixture with the methods a test overrides. */
    private open class FixtureLike : ChatBackend {
        override suspend fun mailCards() = inner.mailCards()
        private val inner = FixtureChatBackend(pieceDelayMs = 0)
        override suspend fun conversations() = inner.conversations()
        override suspend fun page(id: String): ConversationPage = inner.page(id)
        override suspend fun patch(id: String, patch: io.github.enricof64.eri.shared.history.ConversationPatch) = inner.patch(id, patch)
        override suspend fun delete(id: String) = inner.delete(id)
        override suspend fun create() = inner.create()
        override suspend fun connect(hello: ClientMessage.Hello): AssistTransport = inner.connect(hello)
    }
}
