// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui.offline

import io.github.enricof64.eri.chat.FakeLocalBrain
import io.github.enricof64.eri.chat.conversation.ConversationEvent
import io.github.enricof64.eri.chat.conversation.ConversationViewModel
import io.github.enricof64.eri.chat.data.AttachmentBytes
import io.github.enricof64.eri.chat.data.ConversationBus
import io.github.enricof64.eri.chat.data.InMemoryChatCache
import io.github.enricof64.eri.chat.offline.ChatRoute
import io.github.enricof64.eri.chat.offline.InMemoryPendingQueue
import io.github.enricof64.eri.chat.offline.LocalAvailability
import io.github.enricof64.eri.chat.offline.OfflineChat
import io.github.enricof64.eri.chatui.BackendHistorySource
import io.github.enricof64.eri.shared.localbrain.LocalBrainStatus
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.net.ServerReachability
import io.github.enricof64.eri.shared.profile.InMemoryKeyValueStorage
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.launch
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

/**
 * ERI Chat on Android with the queue of messages written offline (SPEC §767): the real [OfflineModel] and [ChatQueue] over a fake server,
 * under a [ConversationViewModel] configured the way `MainActivity` builds it (a phone model to ask, a queue, a disk shared by restarts).
 */
@OptIn(ExperimentalCoroutinesApi::class)
class AndroidChatQueueTest {
    private val job = SupervisorJob()
    private val TestScope.scope get() = CoroutineScope(StandardTestDispatcher(testScheduler) + job)
    @AfterTest fun stop() { job.cancel() }

    private val server = FakeServer().also {
        it.chat("c1", title = "Trip", history = listOf("user" to "hello", "assistant" to "hi"))
    }
    private val disk = InMemoryKeyValueStorage()
    private val brain = FakeLocalBrain(LocalAvailability.NotInstalled)
    private val phoneQueue = InMemoryPendingQueue()
    private val reach = ServerReachability(60_000) { 0L }
    private val notices = mutableListOf<String>()

    private val chatTexts = OfflineChat.Texts(
        system = "SYSTEM", cacheHeader = "CACHE", date = { "D$it" },
        citation = { d, k -> "from the cache of $d · $k" }, kind = { it.uppercase() },
        notInstalled = "install Second Brain", noModel = "download the model", failed = "failed", noAttachments = "no files",
    )

    private class Phone(val queue: ChatQueue, val vm: ConversationViewModel)

    private fun TestScope.phone(
        withQueue: Boolean = true,
        profile: String = "p1",
        ids: Iterator<String> = generateSequence(1) { it + 1 }.map { "t$it" }.iterator(),
    ): Phone {
        val s = scope
        val hello = { ClientMessage.Hello(deviceId = "d", appVersion = "1") }
        val store = PendingStore(disk, profile)
        val model = OfflineModel(server, store, null, s, hello, backoffMs = emptyList())
        val queue = ChatQueue(model, store)
        val vm = ConversationViewModel(
            source = BackendHistorySource(server), cache = InMemoryChatCache(), bus = ConversationBus(),
            connect = { h -> server.connect(h) },
            hello = { sid -> hello().copy(sessionId = sid) },
            readAttachment = { a -> AttachmentBytes(a.name, a.mime, ByteArray(0)) },
            reasoningModel = null,
            texts = ConversationViewModel.Texts("closed", "no actions", "offline"),
            describe = { it.message ?: "failed" },
            offline = OfflineChat(brain, phoneQueue, reach, chatTexts, now = { 1_000.0 }),
            offlineQueue = if (withQueue) model else null,
            scope = s, newTurnId = { ids.next() },
        )
        s.launch { vm.events.collect { if (it is ConversationEvent.Notice) notices += it.text } }
        queue.attach(vm)
        queue.start()
        return Phone(queue, vm)
    }

    /** The network goes away the way Android's reachability reports it: the screen tells the view model and the queue. */
    private fun Phone.goOffline() { server.reachable = false; reach.onNetwork(false); vm.onConnectivity(false); queue.networkChanged(false) }

    private fun Phone.comeBack() { server.reachable = true; reach.onNetwork(true); vm.onConnectivity(true); queue.networkChanged(true) }

    @Test fun offlineWithNoPhoneModelAMessageWaitsInsteadOfBeingRefused() = runTest {
        val p = phone()
        p.vm.open("c1"); advanceUntilIdle()
        p.goOffline(); advanceUntilIdle()
        assertEquals(ChatRoute.LOCAL_NOT_INSTALLED, p.vm.state.value.offlineRoute)
        assertTrue(p.vm.send("see you at nine"))
        advanceUntilIdle()
        assertTrue(notices.isEmpty(), "no «install the app» refusal: $notices")
        assertNull(p.vm.draft.value, "kept, not handed back")
        val waiting = p.queue.pendingHere(p.queue.model.pending.value, p.vm.state.value).single()
        assertEquals("see you at nine", waiting.text)
        assertEquals(PendingState.QUEUED, waiting.state)
        assertTrue(server.texts.isEmpty(), "no attempt: the phone knows it is offline")
    }

    @Test fun backOnlineItGoesOnceInOrderAndTheChatShowsIt() = runTest {
        val p = phone()
        p.vm.open("c1"); advanceUntilIdle()
        p.goOffline(); advanceUntilIdle()
        p.vm.send("first"); p.vm.send("second"); advanceUntilIdle()
        assertEquals(listOf("first", "second"), p.queue.model.pending.value.map { it.text })
        p.comeBack(); advanceUntilIdle()
        assertEquals(listOf("first", "second"), server.texts.map { it.text }, "in the order written, each once")
        assertEquals(2, server.texts.map { it.turnId }.toSet().size)
        assertTrue(p.queue.model.pending.value.isEmpty())
        assertTrue(p.vm.state.value.messages.any { it.text == "answer to second" }, "the chat was reloaded with the answers")
    }

    @Test fun cancelGivesTheTextBackAndItIsNeverSent() = runTest {
        val p = phone()
        p.vm.open("c1"); advanceUntilIdle()
        p.goOffline(); advanceUntilIdle()
        p.vm.send("never mind"); advanceUntilIdle()
        val turn = p.queue.model.pending.value.single().turnId
        p.queue.cancelPending(turn)
        assertEquals("never mind", p.vm.draft.value)
        assertTrue(p.queue.model.pending.value.isEmpty())
        p.comeBack(); advanceUntilIdle()
        assertTrue(server.texts.isEmpty())
    }

    @Test fun aRestartWithMessagesOnDiskSendsEachExactlyOnce() = runTest {
        val first = phone()
        first.vm.open("c1"); advanceUntilIdle()
        first.goOffline(); advanceUntilIdle()
        first.vm.send("before the kill"); advanceUntilIdle()
        first.queue.close()                      // the app dies here: only the disk is left
        server.reachable = true
        val second = phone()                     // a new process over the same storage
        advanceUntilIdle()
        assertEquals(listOf("before the kill"), server.texts.map { it.text })
        assertTrue(second.queue.model.pending.value.isEmpty())
        phone().also { advanceUntilIdle() }      // a third start has nothing left to send
        assertEquals(1, server.texts.size)
    }

    @Test fun whileAWorkSpaceOrAnotherProfileIsActiveNothingIsDelivered() = runTest {
        val p = phone()
        p.vm.open("c1"); advanceUntilIdle()
        p.goOffline(); advanceUntilIdle()
        p.vm.send("personal one"); advanceUntilIdle()
        var held = true
        p.queue.model.hold = { held }
        p.comeBack(); advanceUntilIdle()
        assertTrue(server.texts.isEmpty(), "held: it would go out with the wrong token or into the wrong space")
        assertEquals(1, p.queue.model.pending.value.size)
        held = false
        p.queue.onForeground(); advanceUntilIdle()
        assertEquals(listOf("personal one"), server.texts.map { it.text })
    }

    @Test fun aPhoneModelThatCanAnswerStillAnswersAndNothingIsQueued() = runTest {
        brain.availability = LocalAvailability.Ready(LocalBrainStatus(modelReady = true))
        val p = phone()
        p.vm.open("c1"); advanceUntilIdle()
        p.goOffline(); advanceUntilIdle()
        assertEquals(ChatRoute.LOCAL, p.vm.state.value.offlineRoute)
        assertTrue(p.vm.send("who is my dentist?")); advanceUntilIdle()
        assertTrue(p.queue.model.pending.value.isEmpty(), "answered on the phone: never also queued")
        assertTrue(server.texts.isEmpty())
        assertEquals(1, phoneQueue.items.size, "kept to be stored later, as before")
    }

    @Test fun aSendThatFailsOnTheNetworkWithAPhoneModelStillFallsBackToIt() = runTest {
        brain.availability = LocalAvailability.Ready(LocalBrainStatus(modelReady = true))
        val p = phone()
        p.vm.open("c1"); advanceUntilIdle()
        server.reachable = false                  // the app has not noticed yet (route still null): the socket fails
        assertTrue(p.vm.send("who is my dentist?")); advanceUntilIdle()
        assertTrue(p.queue.model.pending.value.isEmpty(), "never on both")
        assertEquals(1, phoneQueue.items.size)
    }

    @Test fun aSendThatFailsOnTheNetworkWithNoPhoneModelIsKeptNotHandedBack() = runTest {
        val p = phone()
        p.vm.open("c1"); advanceUntilIdle()
        server.reachable = false                  // the app has not noticed yet: the socket fails
        assertTrue(p.vm.send("lost signal")); advanceUntilIdle()
        assertNull(p.vm.draft.value)
        val waiting = p.queue.model.pending.value.single()
        assertEquals("lost signal", waiting.text)
        server.reachable = true
        p.queue.onForeground(); advanceUntilIdle()
        assertEquals(listOf("lost signal"), server.texts.map { it.text })
        assertEquals(1, server.texts.size)
    }

    @Test fun withoutAQueueTheOldRefusalIsKept() = runTest {
        val p = phone(withQueue = false)
        p.vm.open("c1"); advanceUntilIdle()
        p.goOffline(); advanceUntilIdle()
        assertFalse(p.vm.send("anyone there?"))
        advanceUntilIdle()
        assertEquals(listOf("install Second Brain"), notices)
        assertTrue(p.queue.model.pending.value.isEmpty())
    }

    @Test fun aNewChatWrittenOfflineIsCreatedOnceAndOpenedWhenSent() = runTest {
        val p = phone()
        p.vm.newChat(); advanceUntilIdle()
        p.goOffline(); advanceUntilIdle()
        assertTrue(p.vm.send("first message of a new chat")); advanceUntilIdle()
        val here = p.queue.pendingHere(p.queue.model.pending.value, p.vm.state.value)
        assertEquals(1, here.size, "drawn in the new chat, which has no id yet")
        assertNull(here.single().conversationId)
        var listRefreshed = 0
        p.queue.refreshList = { listRefreshed++ }
        p.comeBack(); advanceUntilIdle()
        assertEquals(1, server.creates)
        assertEquals(listOf("first message of a new chat"), server.texts.map { it.text })
        assertEquals("new-1", p.vm.state.value.conversation?.id, "the chat on screen is the one just created")
        assertEquals(1, listRefreshed)
    }

    @Test fun logoutErasesTheQueueOfTheProfileOnly() = runTest {
        val p = phone(profile = "p1")
        p.vm.open("c1"); advanceUntilIdle()
        p.goOffline(); advanceUntilIdle()
        p.vm.send("mine"); advanceUntilIdle()
        PendingStore(disk, "p2").put(PendingMessage(turnId = "x", conversationId = "c9", text = "theirs"))
        assertEquals(1, p.queue.count())
        p.queue.clear()
        assertTrue(PendingStore(disk, "p1").all().isEmpty())
        assertEquals(listOf("theirs"), PendingStore(disk, "p2").all().map { it.text })
    }
}
