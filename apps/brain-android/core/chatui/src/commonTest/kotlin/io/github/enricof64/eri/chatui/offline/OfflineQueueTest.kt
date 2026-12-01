// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui.offline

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
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** The queue itself (SPEC §392): never twice, never lost, never silently dropped. */
@OptIn(ExperimentalCoroutinesApi::class)
class OfflineQueueTest {
    private val job = SupervisorJob()
    private val TestScope.scope get() = CoroutineScope(StandardTestDispatcher(testScheduler) + job)
    @AfterTest fun stop() { job.cancel() }

    private val disk = InMemoryKeyValueStorage()
    private val server = FakeServer().also { it.chat("c1", history = listOf("user" to "hello", "assistant" to "hi")) }
    private val settled = mutableListOf<String>()

    private fun TestScope.model(store: InMemoryKeyValueStorage = disk, profile: String = "p1") =
        OfflineModel(server, PendingStore(store, profile), null, scope, { ClientMessage.Hello(deviceId = "d", appVersion = "1") }, backoffMs = emptyList())
            .also { m -> m.listener = OfflineListener { cid, _ -> settled += cid } }

    private fun msg(turn: String, text: String = "write $turn", cid: String? = "c1", draft: String? = null) =
        PendingMessage(turnId = turn, conversationId = cid, draftKey = draft, text = text, afterSeq = 2, createdAtMs = 1)

    @Test fun aMessageWrittenOfflineWaitsAndIsSentOnceWhenTheServerIsBack() = runTest {
        server.reachable = false
        val m = model(); m.start()
        m.queue(msg("t1"))
        advanceUntilIdle()
        assertTrue(server.texts.isEmpty())
        val waiting = m.pending.value.single()
        assertEquals(PendingState.QUEUED, waiting.state)
        assertEquals("NETWORK", waiting.errorKind) // the reason is kept as a kind, not as a sentence
        server.reachable = true
        m.flushNow(); advanceUntilIdle()
        assertEquals(listOf("t1"), server.texts.map { it.turnId })
        assertEquals("write t1", server.texts.single().text)
        assertEquals("c1", server.texts.single().conversationId)
        assertTrue(m.pending.value.isEmpty())
        assertEquals(listOf("c1"), settled)
    }

    @Test fun theQueueSurvivesARestartAndIsSentExactlyOnce() = runTest {
        server.reachable = false
        model().also { it.start(); it.queue(msg("t1")); advanceUntilIdle() }          // the app dies here
        server.reachable = true
        val reborn = model(); reborn.start()                                            // same storage, new process
        assertEquals(listOf("t1"), reborn.pending.value.map { it.turnId })
        advanceUntilIdle()
        assertEquals(listOf("t1"), server.texts.map { it.turnId })
        assertTrue(reborn.pending.value.isEmpty())
        // a third start finds nothing to send
        model().also { it.start(); advanceUntilIdle() }
        assertEquals(1, server.texts.size)
    }

    @Test fun twoFlushesAtTheSameTimeSendOneText() = runTest {
        val m = model(); m.start()
        m.queue(msg("t1"))
        m.flushNow(); m.flushNow(); m.flushNow()
        advanceUntilIdle()
        assertEquals(1, server.texts.size)
    }

    @Test fun aLiveMessageOfAKilledAppIsLookedUpAndNotSentAgainWhenTheServerHasIt() = runTest {
        // the turn went through the open chat; the app was killed before it learned the end; the server stored it
        PendingStore(disk, "p1").put(msg("t1", text = "stored one").copy(state = PendingState.LIVE))
        server.messages.getValue("c1") += listOf(
            io.github.enricof64.eri.shared.history.HistoryMessage(id = "u", seq = 3, role = "user", content = "stored one"),
            io.github.enricof64.eri.shared.history.HistoryMessage(id = "a", seq = 4, role = "assistant", content = "ok"),
        )
        val m = model(); m.start()
        advanceUntilIdle()
        assertTrue(server.texts.isEmpty(), "it was stored: nothing to send")
        assertTrue(m.pending.value.isEmpty())
    }

    @Test fun anEarlierMessageWithTheSameTextIsNotTakenForThisOne() = runTest {
        // «hello» already exists at seq 1; the queued «hello» is newer (afterSeq 2): the old one must not count
        PendingStore(disk, "p1").put(msg("t1", text = "hello").copy(state = PendingState.LIVE))
        val m = model(); m.start(); advanceUntilIdle()
        assertEquals(listOf("t1"), server.texts.map { it.turnId })
    }

    @Test fun aLiveMessageTheServerNeverGotIsSentAgainWithTheSameTurnId() = runTest {
        PendingStore(disk, "p1").put(msg("t1").copy(state = PendingState.LIVE))
        val m = model(); m.start(); advanceUntilIdle()
        assertEquals(listOf("t1"), server.texts.map { it.turnId })
        assertTrue(m.pending.value.isEmpty())
    }

    @Test fun aSocketThatClosesBeforeTheEndKeepsTheMessageToBeLookedUpNotDropped() = runTest {
        server.mode = FakeServer.Mode.CLOSE_WITHOUT_STORING
        val m = model(); m.start()
        m.queue(msg("t1")); advanceUntilIdle()
        assertEquals(PendingState.VERIFY, m.pending.value.single().state)
        assertEquals(1, server.texts.size)
        server.mode = FakeServer.Mode.ANSWER
        m.flushNow(); advanceUntilIdle()
        assertEquals(listOf("t1", "t1"), server.texts.map { it.turnId }, "same turn id: the server recognises it")
        assertTrue(m.pending.value.isEmpty())
    }

    @Test fun aRefusalIsFailedWithItsKindAndIsNotRetriedByItself() = runTest {
        server.mode = FakeServer.Mode.REFUSE
        val m = model(); m.start()
        m.queue(msg("t1")); advanceUntilIdle()
        val failed = m.pending.value.single()
        assertEquals(PendingState.FAILED, failed.state)
        assertEquals("READ_ONLY", failed.errorKind)
        assertEquals("history.read_only", failed.errorCode)
        m.flushNow(); advanceUntilIdle()
        assertEquals(1, server.texts.size, "no retry loop on a refusal")
        // the person decides: Try again goes through the lookup, then sends
        server.mode = FakeServer.Mode.ANSWER
        m.retry("t1"); advanceUntilIdle()
        assertEquals(2, server.texts.size)
        assertTrue(m.pending.value.isEmpty())
    }

    @Test fun cancelRemovesItAndItIsNeverSent() = runTest {
        server.reachable = false
        val m = model(); m.start()
        m.queue(msg("t1", text = "never mind")); advanceUntilIdle()
        assertEquals("never mind", m.cancel("t1"), "the text is handed back")
        assertTrue(m.pending.value.isEmpty())
        assertTrue(PendingStore(disk, "p1").all().isEmpty(), "gone from the disk too")
        server.reachable = true
        m.flushNow(); advanceUntilIdle()
        assertTrue(server.texts.isEmpty())
        assertNull(m.cancel("t1"))
    }

    @Test fun messagesOfOneChatGoInOrderAndAFailedOneHoldsTheRestBack() = runTest {
        server.mode = FakeServer.Mode.REFUSE
        val m = model(); m.start()
        m.queue(msg("t1")); m.queue(msg("t2")); advanceUntilIdle()
        assertEquals(listOf("t1"), server.texts.map { it.turnId }, "t2 waits behind the failed t1")
        assertEquals(listOf(PendingState.FAILED, PendingState.QUEUED), m.pending.value.map { it.state })
        server.mode = FakeServer.Mode.ANSWER
        m.cancel("t1")
        m.flushNow(); advanceUntilIdle()
        assertEquals(listOf("t1", "t2"), server.texts.map { it.turnId })
    }

    @Test fun inOrderWhenAllGoThrough() = runTest {
        val m = model(); m.start()
        m.queue(msg("t1")); m.queue(msg("t2")); m.queue(msg("t3")); advanceUntilIdle()
        assertEquals(listOf("t1", "t2", "t3"), server.texts.map { it.turnId })
    }

    @Test fun aChatStartedOfflineIsCreatedOnceAndItsMessagesGoToIt() = runTest {
        server.reachable = false
        val m = model(); m.start()
        m.queue(msg("t1", cid = null, draft = "d1")); m.queue(msg("t2", cid = null, draft = "d1")); advanceUntilIdle()
        assertEquals(0, server.creates)
        server.reachable = true
        m.flushNow(); advanceUntilIdle()
        assertEquals(1, server.creates, "one chat for the two messages")
        assertEquals(listOf("new-1", "new-1"), server.texts.map { it.conversationId })
        assertEquals(listOf("t1", "t2"), server.texts.map { it.turnId })
        assertEquals("new-1", settled.first())
    }

    @Test fun theNewChatIdIsSavedBeforeTheTextSoACrashNeverCreatesItTwice() = runTest {
        server.reachable = true
        val m = model(); m.start()
        m.queue(msg("t1", cid = null, draft = "d1"))
        // the chat gets created, then the connection fails: the id must be on the disk now
        server.mode = FakeServer.Mode.CLOSE_WITHOUT_STORING
        advanceUntilIdle()
        assertEquals(1, server.creates)
        assertEquals("new-1", PendingStore(disk, "p1").all().single().conversationId)
        server.mode = FakeServer.Mode.ANSWER
        model().also { it.start(); advanceUntilIdle() }                                  // restart
        assertEquals(1, server.creates, "not created again")
        assertEquals("new-1", server.texts.last().conversationId)
    }

    @Test fun aQueueBelongsToItsProfile() = runTest {
        PendingStore(disk, "p1").put(msg("t1"))
        assertTrue(PendingStore(disk, "p2").all().isEmpty())
        val other = model(profile = "p2"); other.start(); advanceUntilIdle()
        assertTrue(server.texts.isEmpty(), "profile p2 never sends profile p1's message")
    }

    @Test fun anUnreadableQueueIsKeptForAHumanAndNotOverwrittenByNothing() = runTest {
        disk.putString("eri.chat.pending.v1.p1", "{not json")
        assertTrue(PendingStore(disk, "p1").all().isEmpty())
        assertEquals("{not json", disk.getString("eri.chat.pending.v1.p1.unreadable"))
    }

    @Test fun nothingExpiresAnOldMessageStillWaits() = runTest {
        server.reachable = false
        PendingStore(disk, "p1").put(msg("t1").copy(createdAtMs = 1))                      // written "long ago"
        val m = OfflineModel(server, PendingStore(disk, "p1"), null, scope, { ClientMessage.Hello(deviceId = "d", appVersion = "1") },
            now = { 400L * 24 * 3600 * 1000 }, backoffMs = emptyList())
        m.start(); advanceUntilIdle()
        assertEquals(1, m.pending.value.size)
        server.reachable = true
        m.flushNow(); advanceUntilIdle()
        assertEquals(1, server.texts.size)
    }
}
