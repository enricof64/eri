// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.conversation.ChatModels
import io.github.enricof64.eri.chat.conversation.ConversationEvent
import io.github.enricof64.eri.chat.conversation.ConversationViewModel
import io.github.enricof64.eri.chat.conversation.Role
import io.github.enricof64.eri.chat.data.AttachmentBytes
import io.github.enricof64.eri.chat.data.ConversationBus
import io.github.enricof64.eri.chat.data.InMemoryChatCache
import io.github.enricof64.eri.chat.offline.ChatRoute
import io.github.enricof64.eri.chat.offline.InMemoryPendingQueue
import io.github.enricof64.eri.chat.offline.LocalAvailability
import io.github.enricof64.eri.chat.offline.LocalBrain
import io.github.enricof64.eri.chat.offline.LocalGenEvent
import io.github.enricof64.eri.chat.offline.OfflineChat
import io.github.enricof64.eri.chat.offline.OfflineRouter
import io.github.enricof64.eri.chat.offline.PendingSync
import io.github.enricof64.eri.chat.offline.PendingTurn
import io.github.enricof64.eri.shared.localbrain.CacheKinds
import io.github.enricof64.eri.shared.localbrain.CacheSearchRequest
import io.github.enricof64.eri.shared.localbrain.CacheSnippet
import io.github.enricof64.eri.shared.localbrain.LocalBrainStatus
import io.github.enricof64.eri.shared.localbrain.LocalGenerateDone
import io.github.enricof64.eri.shared.localbrain.LocalGenerateRequest
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.net.ServerReachability
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.flow
import kotlinx.coroutines.launch
import kotlinx.coroutines.test.UnconfinedTestDispatcher
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.setMain
import kotlin.test.AfterTest
import kotlin.test.BeforeTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** A local brain answering from a fixed script (fictional data: Alice's dentist). */
class FakeLocalBrain(var availability: LocalAvailability = LocalAvailability.Ready(LocalBrainStatus(modelReady = true))) : LocalBrain {
    val searches = mutableListOf<CacheSearchRequest>()
    val prompts = mutableListOf<LocalGenerateRequest>()
    var snippets = listOf(CacheSnippet(CacheKinds.CONTACTS, "Alice Verdi", "dentist in Springfield", cachedAt = 1_760_000_000_000))
    var reply = listOf("Your dentist ", "is Alice Verdi.")

    override suspend fun availability() = availability
    override suspend fun search(request: CacheSearchRequest): List<CacheSnippet> { searches += request; return snippets }
    override fun generate(request: LocalGenerateRequest): Flow<LocalGenEvent> = flow {
        prompts += request
        reply.forEach { emit(LocalGenEvent.Text(it)) }
        emit(LocalGenEvent.Done(LocalGenerateDone(reply.joinToString(""), backend = "CPU")))
    }
}

@OptIn(ExperimentalCoroutinesApi::class)
class OfflineChatTest {
    private val history = FakeHistory()
    private val bus = ConversationBus()
    private val brain = FakeLocalBrain()
    private val queue = InMemoryPendingQueue()
    private var now = 0L
    private val reach = ServerReachability(60_000) { now }
    private val sockets = mutableListOf<FakeSocket>()
    private var socketFails = false

    @BeforeTest fun setUp() { Dispatchers.setMain(UnconfinedTestDispatcher()) }
    @AfterTest fun tearDown() { Dispatchers.resetMain() }

    private val texts = OfflineChat.Texts(
        system = "SYSTEM", cacheHeader = "CACHE", date = { "D$it" },
        citation = { d, k -> "from the cache of $d · $k" }, kind = { it.uppercase() },
        notInstalled = "install Second Brain", noModel = "download the model", failed = "failed", noAttachments = "no files",
    )

    private fun vm() = ConversationViewModel(
        source = history, cache = InMemoryChatCache(), bus = bus,
        connect = { h ->
            if (socketFails) throw RuntimeException("unreachable")
            FakeSocket().also { sockets += it; it.send(h) }
        },
        hello = { sid -> ClientMessage.Hello(deviceId = "d", appVersion = "t", tts = false, sessionId = sid) },
        readAttachment = { a -> AttachmentBytes(a.name, a.mime, ByteArray(0)) },
        reasoningModel = null,
        texts = ConversationViewModel.Texts("closed", "no actions", "offline"),
        describe = { it.message ?: "error" },
        offline = OfflineChat(brain, queue, reach, texts, now = { 1_000.0 }),
    )

    @Test fun theRouterPrefersTheServerThenTheLocalBrainThenExplainsWhy() {
        val ready = LocalAvailability.Ready(LocalBrainStatus(modelReady = true))
        assertEquals(ChatRoute.SERVER, OfflineRouter.decide(true, ready))
        assertEquals(ChatRoute.SERVER, OfflineRouter.decide(true, LocalAvailability.NotInstalled))
        assertEquals(ChatRoute.LOCAL, OfflineRouter.decide(false, ready))
        assertEquals(ChatRoute.LOCAL_NO_MODEL, OfflineRouter.decide(false, LocalAvailability.NoModel))
        assertEquals(ChatRoute.LOCAL_NOT_INSTALLED, OfflineRouter.decide(false, LocalAvailability.NotInstalled))
        assertEquals(ChatRoute.LOCAL_NOT_INSTALLED, OfflineRouter.decide(false, null))
    }

    @Test fun offlineTheTurnIsAnsweredLocallyWithACacheCitationAndQueued() = runTest {
        val v = vm()
        reach.onNetwork(false)
        v.onConnectivity(false)
        assertTrue(v.state.value.local)
        assertTrue(v.send("who is my dentist?"))

        val s = v.state.value
        assertFalse(s.busy)
        val answer = s.messages.last()
        assertEquals(Role.ASSISTANT, answer.role)
        assertTrue(answer.offline && answer.text.startsWith("Your dentist is Alice Verdi."), answer.text)
        assertTrue(answer.text.endsWith("*from the cache of D1760000000000 · CONTACTS*"), answer.text)
        assertTrue(s.conversation!!.id.startsWith(PendingTurn.LOCAL_PREFIX), "a chat started offline lives on the phone")
        assertTrue(sockets.isEmpty() && history.created.isEmpty(), "nothing went to the server")
        // the prompt: system with the cache snippet, then the question
        val prompt = brain.prompts.single().messages
        assertTrue(prompt.first().text.startsWith("SYSTEM") && "Alice Verdi" in prompt.first().text)
        assertEquals("who is my dentist?", prompt.last().text)
        val queued = queue.items.single()
        assertEquals("who is my dentist?", queued.question)
        assertEquals(answer.text, queued.answer)
        assertEquals("local:CPU", queued.model)
    }

    @Test fun backOnlineTheQueueIsStoredOnceAndTheServerCopyShown() = runTest {
        val v = vm()
        reach.onNetwork(false)
        v.onConnectivity(false)
        v.send("who is my dentist?")
        v.send("and her town?")
        assertEquals(2, queue.items.size)

        reach.onNetwork(true)
        v.onConnectivity(true)
        assertNull(v.state.value.offlineRoute)
        assertTrue(queue.items.isEmpty(), "queue drained")
        val cid = history.created.single().let { history.conversations.keys.single() }
        assertEquals(cid, v.state.value.conversation?.id, "the screen now shows the server conversation")
        assertEquals(listOf("user", "assistant", "user", "assistant"), history.pages[cid]!!.map { it.role })
        assertTrue(history.pages[cid]!!.all { it.offline })
        assertTrue(v.state.value.messages.all { it.offline }, "reloaded from the server, still flagged")
        assertTrue(sockets.isEmpty(), "offline turns are never re-run on the server")
    }

    @Test fun aRetriedSyncNeverStoresATurnTwice() = runTest {
        history.conversations["c1"] = conv("c1")
        val t = PendingTurn("t1", "c1", question = "q", answer = "a", askedAt = 1.0, answeredAt = 2.0)
        queue.add(t)
        history.offline = true
        val failed = PendingSync(history, queue).sync()
        assertEquals(1, failed.failed)
        assertEquals(1, queue.items.size, "kept for the next time online")
        history.offline = false
        PendingSync(history, queue).sync()
        queue.add(t)                                   // e.g. the app died before removing it
        PendingSync(history, queue).sync()
        assertEquals(listOf("t1-u", "t1-a"), history.pages["c1"]!!.map { it.id })
    }

    @Test fun aChatStartedOfflineIsCreatedOnceEvenIfTheAppendFails() = runTest {
        queue.add(PendingTurn("t1", "offline-x", projectId = "p1", question = "q", answer = "a", askedAt = 1.0, answeredAt = 2.0))
        val sync = PendingSync(object : io.github.enricof64.eri.chat.data.HistorySource by history {
            var first = true
            override suspend fun appendOfflineTurns(id: String, body: io.github.enricof64.eri.shared.history.OfflineTurnsRequest) =
                if (first) { first = false; throw io.github.enricof64.eri.shared.net.BrainApiException(0, "network", "x") } else history.appendOfflineTurns(id, body)
        }, queue)
        sync.sync()
        val created = queue.items.single().conversationId
        assertFalse(created.startsWith("offline-"), "remapped before the append")
        sync.sync()
        assertEquals(1, history.created.size)
        assertEquals("p1", history.created.single().projectId)
        assertTrue(queue.items.isEmpty())
    }

    @Test fun withoutSecondBrainOrItsModelTheChatSaysHowToGetIt() = runTest {
        val events = mutableListOf<ConversationEvent>()
        val v = vm()
        backgroundScope.launch(UnconfinedTestDispatcher(testScheduler)) { v.events.collect { events += it } }
        brain.availability = LocalAvailability.NotInstalled
        reach.onNetwork(false)
        v.onConnectivity(false)
        assertEquals(ChatRoute.LOCAL_NOT_INSTALLED, v.state.value.offlineRoute)
        assertFalse(v.send("hello"))
        brain.availability = LocalAvailability.NoModel
        v.onConnectivity(false)
        assertFalse(v.send("hello"))
        assertEquals(listOf("install Second Brain", "download the model"), events.filterIsInstance<ConversationEvent.Notice>().map { it.text })
        assertTrue(v.state.value.messages.isEmpty())
    }

    @Test fun aServerThatDoesNotAnswerFallsBackToThePhoneForTheSameTurn() = runTest {
        history.conversations["c1"] = conv("c1")
        val v = vm()
        v.open("c1")
        socketFails = true
        assertTrue(v.send("who is my dentist?"))
        assertFalse(reach.online(), "the failure is remembered by the shared rule")
        assertTrue(v.state.value.local)
        val last = v.state.value.messages.last()
        assertTrue(last.offline && "Alice Verdi" in last.text)
        assertEquals("c1", queue.items.single().conversationId)
    }

    @Test fun thePhonesModelIsOfferedOnlyWhenReadyAndNeverSentToTheServer() = runTest {
        brain.availability = LocalAvailability.NoModel
        val v = vm()
        assertNull(v.modelChoice.value.localModel, "not downloaded: not offered")
        v.selectModel(ChatModels.PHONE)
        assertNull(v.modelChoice.value.selected)
        brain.availability = LocalAvailability.Ready(LocalBrainStatus(modelReady = true, modelName = "Gemma 3n"))
        v.onForeground()
        assertEquals("Gemma 3n", v.modelChoice.value.localModel)
        v.selectModel(ChatModels.PHONE)
        assertTrue(v.modelChoice.value.phoneSelected && v.state.value.local)
        assertNull(ChatModels.effective(ChatModels.PHONE, reasoning = false, reasoningModel = "r"))
        // the model goes away (deleted in ERI Brain): the pick falls back to «Automatico»
        brain.availability = LocalAvailability.NoModel
        v.onForeground()
        assertNull(v.modelChoice.value.selected)
        assertFalse(v.state.value.local)
    }

    @Test fun pickedOnlineThePhoneAnswersAndTheTurnIsStoredOnTheServer() = runTest {
        history.conversations["c1"] = conv("c1")
        brain.availability = LocalAvailability.Ready(LocalBrainStatus(modelReady = true, modelName = "Gemma 3n"))
        val v = vm()
        v.open("c1")
        v.selectModel(ChatModels.PHONE)
        assertTrue(v.send("who is my dentist?"))
        assertTrue(sockets.isEmpty(), "no server turn, no tools")
        assertEquals("who is my dentist?", brain.prompts.single().messages.last().text)
        assertTrue(queue.items.isEmpty(), "online: stored on the server right away")
        assertEquals(listOf("user", "assistant"), history.pages["c1"]!!.map { it.role })
        assertTrue(v.modelChoice.value.phoneSelected, "the pick stays for the next turn")
    }
}

