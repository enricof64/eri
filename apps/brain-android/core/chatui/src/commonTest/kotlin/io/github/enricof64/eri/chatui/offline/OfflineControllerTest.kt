// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui.offline

import io.github.enricof64.eri.chat.data.InMemoryChatCache
import io.github.enricof64.eri.chatui.ChatHost
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.profile.InMemoryKeyValueStorage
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
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** ERI Chat with the offline queue and copy (SPEC §392), and without them (ERI Brain's Chat tab: nothing changes). */
@OptIn(ExperimentalCoroutinesApi::class)
class OfflineControllerTest {
    private val job = SupervisorJob()
    private val TestScope.scope get() = CoroutineScope(StandardTestDispatcher(testScheduler) + job)
    @AfterTest fun stop() { job.cancel() }

    private val server = FakeServer().also {
        it.chat("c1", title = "Trip", history = listOf("user" to "hello", "assistant" to "hi"))
        it.chat("c2", title = "Other", history = listOf("user" to "x", "assistant" to "y"))
    }
    private val cache = InMemoryChatCache()
    private val kv = InMemoryKeyValueStorage()

    private fun TestScope.controller(withOffline: Boolean = true, ids: Iterator<String> = generateSequence(1) { it + 1 }.map { "t$it" }.iterator()): ChatHost {
        val s = scope
        val hello = { ClientMessage.Hello(deviceId = "d", appVersion = "1") }
        return ChatHost(
            backend = server, scope = s, hello = hello, describe = { it.message ?: "failed" }, connectionLost = "lost",
            newTurnId = { ids.next() },
            offline = if (withOffline) OfflineModel(server, PendingStore(kv, "p1"), cache, s, hello, backoffMs = emptyList()) else null,
        )
    }

    @Test fun aNetworkFailureQueuesTheMessageInsteadOfHandingItBack() = runTest {
        val c = controller()
        c.open("c1"); advanceUntilIdle()
        server.reachable = false
        assertTrue(c.send("see you at nine"))
        advanceUntilIdle()
        val s = c.state.value
        assertNull(s.handBack, "the text is not given back: it is kept")
        assertFalse(s.conversation.busy)
        assertEquals(2, s.conversation.messages.size, "the chat shows what the server has; the new message is drawn from the queue")
        val waiting = c.pendingHere(c.offlinePending.value, s.conversation).single()
        assertEquals("see you at nine", waiting.text)
        assertEquals(PendingState.QUEUED, waiting.state)
        assertEquals("NETWORK", waiting.errorKind)
        // the server is back: it goes, once, and the chat shows it
        server.reachable = true
        c.onForeground(); advanceUntilIdle()
        assertEquals(listOf("t2"), server.texts.map { it.turnId }, "the turn id made when Send was pressed (t1 is the new-chat key)")
        assertTrue(c.offlinePending.value.isEmpty())
        assertTrue(c.state.value.conversation.messages.any { it.text == "see you at nine" })
    }

    @Test fun withoutTheOfflineQueueANetworkFailureStillHandsTheTextBack() = runTest {
        val c = controller(withOffline = false)
        c.open("c1"); advanceUntilIdle()
        server.reachable = false
        assertTrue(c.send("see you at nine"))
        advanceUntilIdle()
        assertEquals("see you at nine", c.state.value.handBack)
        assertTrue(c.state.value.conversation.messages.last().isError)
        assertTrue(c.offlinePending.value.isEmpty())
        assertFalse(c.canQueue(c.state.value.conversation))
    }

    @Test fun theChatListAndAChatAreServedFromTheCopyWhenTheServerIsOut() = runTest {
        val c = controller()
        c.refreshList(); advanceUntilIdle()
        c.open("c1"); advanceUntilIdle()
        c.back(); advanceUntilIdle()
        server.reachable = false
        c.refreshList(); advanceUntilIdle()
        val list = c.state.value.list
        assertTrue(list.fromCache)
        assertEquals(listOf("c1", "c2"), list.items.map { it.id })
        assertNull(list.error)
        c.open("c1"); advanceUntilIdle()
        val s = c.state.value.conversation
        assertTrue(s.offlineCopy)
        assertEquals(listOf("hello", "hi"), s.messages.map { it.text })
        assertFalse(s.canSend, "the shared rule is unchanged")
        assertTrue(c.canQueue(s))
        assertFalse(c.state.value.openOffline, "it is not the error page")
        // a chat never opened has no copy: the error page, as before
        c.open("c2"); advanceUntilIdle()
        assertTrue(c.state.value.openOffline)
    }

    @Test fun searchOfflineFiltersTheCopy() = runTest {
        val c = controller()
        c.refreshList(); advanceUntilIdle()
        server.reachable = false
        c.search("oth"); advanceUntilIdle()
        assertEquals(listOf("c2"), c.state.value.list.items.map { it.id })
        assertTrue(c.state.value.list.fromCache)
    }

    @Test fun aMessageWrittenInTheOfflineCopyWaitsWithoutAnAttemptAndGoesWhenBack() = runTest {
        val c = controller()
        c.open("c1"); advanceUntilIdle()
        c.back(); advanceUntilIdle()
        server.reachable = false
        c.open("c1"); advanceUntilIdle()
        val connects = server.connects
        assertTrue(c.send("later"))
        advanceUntilIdle()
        assertEquals(connects, server.connects, "no attempt is made on a server known to be out")
        assertEquals(PendingState.QUEUED, c.offlinePending.value.single().state)
        server.reachable = true
        c.onForeground(); advanceUntilIdle()
        assertEquals(listOf("later"), server.texts.map { it.text })
        assertFalse(c.state.value.conversation.offlineCopy, "the real chat replaced the copy")
        assertTrue(c.state.value.conversation.messages.any { it.text == "later" })
        // writing twice keeps the order
    }

    @Test fun twoMessagesWrittenOfflineKeepTheirOrder() = runTest {
        val c = controller()
        c.open("c1"); advanceUntilIdle()
        server.reachable = false
        c.send("first"); advanceUntilIdle()
        c.send("second"); advanceUntilIdle()
        assertEquals(listOf("first", "second"), c.offlinePending.value.map { it.text })
        server.reachable = true
        c.onForeground(); advanceUntilIdle()
        assertEquals(listOf("first", "second"), server.texts.map { it.text })
    }

    @Test fun aChatStartedOfflineWaitsAndIsOpenedWhenItIsSent() = runTest {
        server.reachable = false
        val c = controller()
        c.newChat()
        assertTrue(c.send("my first question"))
        advanceUntilIdle()
        val s = c.state.value.conversation
        assertNull(s.conversation)
        assertEquals("my first question", c.pendingHere(c.offlinePending.value, s).single().text, "drawn in the new chat, not lost")
        assertEquals(0, server.creates)
        server.reachable = true
        c.onForeground(); advanceUntilIdle()
        assertEquals(1, server.creates)
        assertEquals("new-1", c.state.value.conversation.conversation?.id, "the new chat is opened once it exists")
        assertEquals(1, server.texts.size)
    }

    @Test fun cancelGivesTheTextBackAndNothingIsSent() = runTest {
        val c = controller()
        c.open("c1"); advanceUntilIdle()
        server.reachable = false
        c.send("changed my mind"); advanceUntilIdle()
        c.cancelPending(c.offlinePending.value.single().turnId)
        assertEquals("changed my mind", c.state.value.handBack)
        server.reachable = true
        c.onForeground(); advanceUntilIdle()
        assertTrue(server.texts.isEmpty())
    }

    @Test fun anOnlineSendIsKeptOnDiskUntilTheServerAnswersAndThenForgotten() = runTest {
        val c = controller()
        c.open("c1"); advanceUntilIdle()
        c.send("online one"); advanceUntilIdle()
        assertEquals(1, server.texts.size)
        assertTrue(PendingStore(kv, "p1").all().isEmpty(), "Done forgets it")
        assertTrue(c.offlinePending.value.isEmpty())
    }

    @Test fun listChangesOnTheOfflineCopyAreRefusedWithAPreciseSentenceAndSendNothing() = runTest {
        val c = controller()
        c.refreshList(); advanceUntilIdle()
        server.reachable = false
        c.refreshList(); advanceUntilIdle()
        val row = c.state.value.list.items.first()
        c.pin(row); c.delete(row); advanceUntilIdle()
        val list = c.state.value.list
        assertTrue(list.fromCache)
        assertEquals(listOf("c1", "c2"), list.items.map { it.id }, "no row moved or vanished")
        assertTrue(list.actionError?.isNotBlank() == true)
    }

    @Test fun theSavedCopyOfAnOwnChatIsWritableAndOfAReadOnlyChatIsNot() = runTest {
        server.chat("ro", title = "Shared", history = listOf("user" to "x", "assistant" to "y"))
        server.chats["ro"] = server.chats.getValue("ro").copy(readOnly = true)
        val c = controller()
        c.open("c1"); advanceUntilIdle(); c.back(); advanceUntilIdle()
        c.open("ro"); advanceUntilIdle(); c.back(); advanceUntilIdle()
        server.reachable = false
        c.open("c1"); advanceUntilIdle()
        // the screen shows the «read here but not continued» bar when !canSend && !canQueue: for an own chat it must not
        assertTrue(c.state.value.conversation.offlineCopy)
        assertTrue(c.canQueue(c.state.value.conversation), "own chat: queue composer, no read-only bar")
        c.open("ro"); advanceUntilIdle()
        assertTrue(c.state.value.conversation.offlineCopy)
        assertFalse(c.canQueue(c.state.value.conversation), "a chat that was read-only when saved stays read-only")
        assertFalse(c.send("nope"))
    }
}
