// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.conversation.ConversationEvent
import io.github.enricof64.eri.chat.conversation.ConversationViewModel
import io.github.enricof64.eri.chat.conversation.MemoryOutboxStore
import io.github.enricof64.eri.chat.conversation.Outbox
import io.github.enricof64.eri.chat.conversation.OutboxAction
import io.github.enricof64.eri.chat.conversation.OutboxEntry
import io.github.enricof64.eri.chat.conversation.Role
import io.github.enricof64.eri.chat.conversation.UiMessage
import io.github.enricof64.eri.chat.data.AttachmentBytes
import io.github.enricof64.eri.chat.data.ConversationBus
import io.github.enricof64.eri.chat.data.InMemoryChatCache
import io.github.enricof64.eri.shared.history.TurnStatus
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.model.ServerMessage
import io.github.enricof64.eri.shared.net.BrainApiException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.launch
import kotlinx.coroutines.test.UnconfinedTestDispatcher
import kotlinx.coroutines.test.advanceUntilIdle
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

/**
 * SPEC §16.8.1 — a sent message is never lost. Field report 2026-10-14: the
 * user sent a message while brain-assist was being recreated by a deploy, left
 * the app, came back: the conversation was reloaded from the server, which had
 * never stored it, and the message was gone.
 */
@OptIn(ExperimentalCoroutinesApi::class)
class OutboxTest {

    // ── the policy ──────────────────────────────────────────────────────────

    private val now = 1_000_000_000L
    private fun entry(text: String = "is one probe broken?", at: Long = now - 30_000, attempts: Int = 1, files: Boolean = false) =
        OutboxEntry("t1", "c1", text, sentAtMs = at, attempts = attempts, hadFiles = files)

    private fun user(text: String, id: String = "u") = UiMessage(id, Role.USER, text)

    @Test fun aMessageIsDeliveredWhenTheReloadedBranchShowsIt() {
        assertTrue(Outbox.stored(entry(), listOf(user("hello"), user("is one probe broken?"))))
        // a turn with files: the server puts a line naming them first
        assertTrue(Outbox.stored(entry(), listOf(user("[file allegati: probe.jpg]\nis one probe broken?"))))
        assertFalse(Outbox.stored(entry(), listOf(user("hello"))))
        // the phone's own bubble is not the server's copy
        assertFalse(Outbox.stored(entry(), listOf(user("is one probe broken?", id = "${UiMessage.LOCAL_PREFIX}u-t1"))))
    }

    @Test fun aFreshMessageIsResentAnOldOneOrOneWithFilesIsHandedBack() {
        assertEquals(OutboxAction.DELIVERED, Outbox.decide(entry(), listOf(user("is one probe broken?")), now))
        assertEquals(OutboxAction.RESEND, Outbox.decide(entry(), emptyList(), now))
        assertEquals(OutboxAction.RESTORE, Outbox.decide(entry(at = now - Outbox.RESEND_WINDOW_MS - 1), emptyList(), now))
        assertEquals(OutboxAction.RESTORE, Outbox.decide(entry(attempts = Outbox.MAX_ATTEMPTS), emptyList(), now))
        assertEquals(OutboxAction.RESTORE, Outbox.decide(entry(files = true), emptyList(), now))
    }

    @Test fun putReplacesTheSameTurnAndDropsExpiredEntries() {
        val old = OutboxEntry("t0", "c0", "old", sentAtMs = now - Outbox.MAX_AGE_MS)
        val other = OutboxEntry("t2", "c2", "other", sentAtMs = now - 1_000)
        val out = Outbox.put(listOf(old, entry(), other), entry().copy(attempts = 2), now)
        assertEquals(listOf("t2", "t1"), out.map { it.turnId })
        assertEquals(2, out.last().attempts)
        assertEquals("t1", Outbox.of(out, "c1")?.turnId)
        assertNull(Outbox.of(out, "c9"))
    }

    // ── the view model ──────────────────────────────────────────────────────

    private val history = FakeHistory()
    private val outbox = MemoryOutboxStore()
    private val sockets = mutableListOf<FakeSocket>()
    private var nextSocket: () -> FakeSocket = { FakeSocket() }
    private var clock = now
    private val down: () -> FakeSocket = { throw BrainApiException(0, "network", "unreachable") }

    @BeforeTest fun setUp() { Dispatchers.setMain(UnconfinedTestDispatcher()) }
    @AfterTest fun tearDown() { Dispatchers.resetMain() }

    private fun vm() = ConversationViewModel(
        source = history,
        cache = InMemoryChatCache(),
        bus = ConversationBus(),
        connect = { h -> nextSocket().also { sockets += it; it.send(h) } },
        hello = { sid -> ClientMessage.Hello(deviceId = "d", appVersion = "t", tts = false, sessionId = sid) },
        readAttachment = { a -> AttachmentBytes(a.name, a.mime, ByteArray(1)) },
        reasoningModel = null,
        texts = ConversationViewModel.Texts("closed", "no actions", "offline", notDelivered = "not delivered"),
        describe = { it.message ?: "error" },
        outboxStore = outbox,
        nowMs = { clock },
    )

    private fun texts() = sockets.flatMap { it.sent }.filterIsInstance<ClientMessage.Text>()

    /** The server stores a turn when it answers it: the question and the answer show up in the page. */
    private fun answers(cid: String, socket: FakeSocket) {
        socket.onText = { t ->
            history.pages[cid] = history.pages[cid].orEmpty() +
                msg("u-${t.turnId}", "user", t.text, seq = 1) + msg("a-${t.turnId}", "assistant", "Two different spots.", "u-${t.turnId}", seq = 2)
            socket.emit(ServerMessage.Done(t.turnId, conversationId = cid, messageId = "a-${t.turnId}"))
        }
    }

    @Test fun aMessageSentAsTheServerRestartsIsSentAgainOnReturnNotDropped() = runTest {
        val first = FakeSocket().apply { autoAnswer = false }
        nextSocket = { first }
        val v = vm()
        v.send("is one probe broken?")
        val turn = texts().single().turnId
        val cid = v.state.value.conversation!!.id
        assertEquals(listOf(turn), outbox.load().map { it.turnId })

        // the user leaves the app; the server is recreated and never ran the turn
        v.onBackground()
        nextSocket = down
        first.close()
        advanceUntilIdle()
        history.turnStates[cid] = TurnStatus(cid, "error", turn, error = "interrupted")

        // back in the app: attach says the turn is over, the reloaded page does not have it
        val second = FakeSocket().apply {
            autoAnswer = false
            onAttach = { a -> emit(ServerMessage.TurnState(a.conversationId, "error", turn, error = "interrupted")) }
        }
        answers(cid, second)
        nextSocket = { second }
        clock += 60_000
        v.onForeground()
        advanceUntilIdle()

        val resent = second.sent.filterIsInstance<ClientMessage.Text>().single()
        assertEquals(turn, resent.turnId, "same turn id: the server never answers it twice")
        assertEquals("is one probe broken?", resent.text)
        assertEquals(cid, resent.conversationId)
        val s = v.state.value
        assertFalse(s.busy)
        assertEquals(listOf("is one probe broken?", "Two different spots."), s.messages.map { it.text })
        assertTrue(outbox.load().isEmpty())
    }

    @Test fun aMessageTheServerAlreadyStoredIsNotSentTwice() = runTest {
        val first = FakeSocket().apply { autoAnswer = false }
        nextSocket = { first }
        val v = vm()
        v.send("is one probe broken?")
        val turn = texts().single().turnId
        val cid = v.state.value.conversation!!.id
        v.onBackground()
        nextSocket = down
        first.close()
        advanceUntilIdle()
        // it ran detached and was stored meanwhile
        history.pages[cid] = listOf(msg("u1", "user", "is one probe broken?", seq = 1),
            msg("a1", "assistant", "Two different spots.", "u1", seq = 2))
        nextSocket = { FakeSocket().apply { autoAnswer = false; onAttach = { a -> emit(ServerMessage.TurnState(a.conversationId, "done", turn)) } } }
        v.onForeground()
        advanceUntilIdle()
        assertEquals(1, texts().size)
        assertEquals("Two different spots.", v.state.value.messages.last().text)
        assertTrue(outbox.load().isEmpty())
    }

    @Test fun afterTheAppWasKilledTheUnsentMessageIsSentWhenTheChatOpens() = runTest {
        history.conversations["c1"] = conv("c1")
        history.pages["c1"] = listOf(msg("u0", "user", "T-bone core temperature?", seq = 1),
            msg("a0", "assistant", "122 °F.", "u0", seq = 2))
        outbox.save(listOf(OutboxEntry("t-lost", "c1", "is one probe broken?", sentAtMs = clock - 90_000)))
        val socket = FakeSocket().apply { autoAnswer = false }
        answers("c1", socket)
        nextSocket = { socket }
        val v = vm()
        v.open("c1")
        advanceUntilIdle()
        val sent = texts().single()
        assertEquals("t-lost", sent.turnId)
        assertEquals("is one probe broken?", sent.text)
        assertEquals("is one probe broken?", v.state.value.messages.first { it.role == Role.USER && it.text.contains("probe") }.text)
        assertTrue(outbox.load().isEmpty())
    }

    @Test fun anOldUnsentMessageGoesBackToTheComposerInsteadOfBeingSent() = runTest {
        history.conversations["c1"] = conv("c1")
        history.pages["c1"] = listOf(msg("u0", "user", "earlier", seq = 1), msg("a0", "assistant", "reply", "u0", seq = 2))
        outbox.save(listOf(OutboxEntry("t-old", "c1", "is one probe broken?", sentAtMs = clock - 2 * 60 * 60 * 1000L)))
        val v = vm()
        val events = mutableListOf<ConversationEvent>()
        backgroundScope.launch(UnconfinedTestDispatcher(testScheduler)) { v.events.collect { events += it } }
        v.open("c1")
        advanceUntilIdle()
        assertTrue(texts().isEmpty())
        assertEquals("is one probe broken?", v.draft.value)
        assertTrue(events.any { it is ConversationEvent.Notice && it.text == "not delivered" })
        assertTrue(outbox.load().isEmpty())
    }

    @Test fun aTurnTheServerRefusesPutsTheTextBackInTheComposer() = runTest {
        val socket = FakeSocket().apply { autoAnswer = false }
        socket.onText = { t -> socket.emit(ServerMessage.Error(t.turnId, "models.budget_exceeded", "budget")) }
        nextSocket = { socket }
        val v = vm()
        v.send("is one probe broken?")
        advanceUntilIdle()
        assertFalse(v.state.value.busy)
        assertEquals("is one probe broken?", v.draft.value)
        assertTrue(outbox.load().isEmpty())
    }

    @Test fun aServerThatCannotBeReachedAtSendTimeHandsTheTextBack() = runTest {
        nextSocket = down
        val v = vm()
        v.send("is one probe broken?")
        advanceUntilIdle()
        assertEquals("is one probe broken?", v.draft.value)
        assertTrue(outbox.load().isEmpty())
    }

    @Test fun aStoppedTurnIsNotSentAgain() = runTest {
        val socket = FakeSocket().apply { autoAnswer = false }
        nextSocket = { socket }
        val v = vm()
        v.send("write a long story")
        v.stop()
        advanceUntilIdle()
        assertTrue(outbox.load().isEmpty())
    }
}
