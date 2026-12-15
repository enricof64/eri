// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.conversation.BoardCardModel
import io.github.enricof64.eri.chat.conversation.BoardUi
import io.github.enricof64.eri.chat.conversation.ConversationReducer
import io.github.enricof64.eri.chat.conversation.ConversationViewModel
import io.github.enricof64.eri.chat.conversation.ensureBoard
import io.github.enricof64.eri.chat.conversation.startBoard
import io.github.enricof64.eri.chat.conversation.stopBoard
import io.github.enricof64.eri.chat.conversation.stopBoardCard
import io.github.enricof64.eri.chat.data.AttachmentBytes
import io.github.enricof64.eri.chat.data.ConversationBus
import io.github.enricof64.eri.chat.data.InMemoryChatCache
import io.github.enricof64.eri.shared.history.BoardCardState
import io.github.enricof64.eri.shared.history.BoardExecutor
import io.github.enricof64.eri.shared.history.BoardSnapshot
import io.github.enricof64.eri.shared.history.BoardTask
import io.github.enricof64.eri.shared.history.BoardCardError
import io.github.enricof64.eri.shared.history.ChatPrefs
import io.github.enricof64.eri.shared.history.HistoryMessage
import io.github.enricof64.eri.shared.history.TurnStatus
import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.model.ServerMessage
import io.github.enricof64.eri.shared.model.WsCodec
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.UnconfinedTestDispatcher
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.setMain
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlin.test.AfterTest
import kotlin.test.BeforeTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertIs
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** SPEC §915.7: the chat board card, from the wire to the model and the view model. Fictional data. */
@OptIn(ExperimentalCoroutinesApi::class)
class ChatBoardTest {

    @BeforeTest fun setUp() { Dispatchers.setMain(UnconfinedTestDispatcher()) }
    @AfterTest fun tearDown() { Dispatchers.resetMain() }

    private fun card(id: String, n: Int, state: String = "todo", waiting: Boolean = false, elapsed: Double = 0.0, short: String = "",
                     error: BoardCardError? = null, approvals: List<String> = emptyList(), agent: String? = null) =
        BoardCardState(id, n, "Question $n", state, waiting, BoardExecutor(if (agent != null) "agent" else "model", agent), short, error, elapsed, 0, approvals)

    private fun snap(rev: Int, state: String = "running", cards: List<BoardCardState> = listOf(card("k1", 1, "doing", elapsed = 4.0), card("k2", 2))) =
        BoardSnapshot(id = "bg1", rev = rev, state = state, total = cards.size, done = cards.count { it.state == "done" }, cards = cards)

    // ── the wire ────────────────────────────────────────────────────────────

    @Test fun aBoardUpdateEventCarriesTheSnapshot() {
        val m = WsCodec.decodeServer("""{"type":"conversation_updated","conversation_id":"c1","reason":"board_update","board_id":"bg1","rev":3,
            "board":{"id":"bg1","rev":3,"state":"running","source":"person","done":1,"total":2,"limits":{"cards":6,"parallel":3},
            "cards":[{"id":"k1","n":1,"title":"Tax A","state":"done","waiting":false,"deps":[],"executor":{"kind":"agent","agent":"Fiscale"},
            "result_short":"30 April","sources":[],"error":null,"elapsed_s":8.5,"attempts":1,"approvals":["ap1"]},
            {"id":"k2","n":2,"title":"Tax B","state":"blocked","error":{"code":"timeout","text":"too slow"}}]}}""")
        val u = assertIs<ServerMessage.ConversationUpdated>(m)
        assertEquals("board_update", u.reason)
        val b = u.board!!
        assertEquals(3, b.rev)
        assertEquals("Fiscale", b.cards[0].executor?.agent)
        assertEquals(listOf("ap1"), b.cards[0].approvals)
        assertEquals("timeout", b.cards[1].error?.code)
    }

    @Test fun anOlderServerEventStillDecodesWithoutABoard() {
        val u = assertIs<ServerMessage.ConversationUpdated>(WsCodec.decodeServer("""{"type":"conversation_updated","conversation_id":"c1","reason":"x"}"""))
        assertNull(u.board)
        assertNull(u.boardId)
    }

    @Test fun theBoardPrefIsNeverSentUnlessSet() {
        // the app saves the whole prefs object: another pref's save must not turn the web's switch off
        assertFalse("board" in BrainJson.encodeToString(ChatPrefs.serializer(), ChatPrefs(showThinking = true, ironicTone = true)))
        assertTrue("\"board\":true" in BrainJson.encodeToString(ChatPrefs.serializer(), ChatPrefs(board = true)))
        assertEquals(true, BrainJson.decodeFromString(ChatPrefs.serializer(), """{"board":true}""").board)
        assertNull(BrainJson.decodeFromString(ChatPrefs.serializer(), """{}""").board)
    }

    @Test fun aStoredBoardEntryKnowsItsBoard() {
        fun entry(kind: String, event: JsonObject?) = HistoryMessage(id = "m1", role = "assistant", content = "x", kind = kind, event = event)
        val ev = JsonObject(mapOf("type" to JsonPrimitive("board"), "board_id" to JsonPrimitive("bg1"), "rev" to JsonPrimitive(1)))
        assertEquals("bg1", ConversationReducer.fromArchive(entry("board", ev)).boardId)
        assertNull(ConversationReducer.fromArchive(entry("board_answer", ev)).boardId)
        assertNull(ConversationReducer.fromArchive(entry("board", null)).boardId)
    }

    // ── the card's model ────────────────────────────────────────────────────

    @Test fun runningCardTicksFromWhenTheSnapshotCame() {
        val m = BoardCardModel.of(snap(1, cards = listOf(card("k1", 1, "doing", elapsed = 4.0), card("k2", 2, "doing", waiting = true),
            card("k3", 3, "done", elapsed = 9.5, short = "ok"))), nowMs = 10_000, receivedAtMs = 7_000)
        assertEquals(listOf(BoardCardModel.View.DOING, BoardCardModel.View.WAITING, BoardCardModel.View.DONE), m.cards.map { it.view })
        assertEquals(7_000L, m.cards[0].elapsedMs); assertTrue(m.cards[0].ticking)
        assertNull(m.cards[1].elapsedMs)
        assertEquals(9_500L, m.cards[2].elapsedMs); assertFalse(m.cards[2].ticking)
        assertEquals(1, m.running)
    }

    @Test fun stopIsOfferedForOpenCardsOfALiveBoardOnly() {
        val live = BoardCardModel.of(snap(1, cards = listOf(card("a", 1, "todo"), card("b", 2, "doing"), card("c", 3, "done"))), 0)
        assertEquals(listOf(true, true, false), live.cards.map { it.canStop }); assertTrue(live.canStopAll)
        val synth = BoardCardModel.of(snap(1, "synthesizing"), 0)
        assertFalse(synth.canStopAll); assertTrue(synth.cards.none { it.canStop })
        val stopped = BoardCardModel.of(snap(2, "stopped", listOf(card("a", 1, "blocked", error = BoardCardError("cancelled", "Stopped")))), 0)
        assertFalse(stopped.canStopAll); assertFalse(stopped.live)
        assertEquals("cancelled", stopped.cards[0].errorCode)
        assertEquals(1, stopped.failed)
    }

    @Test fun planningOffersStartNow() {
        assertTrue(BoardCardModel.of(snap(1, "planning"), 0).canStart)
        assertFalse(BoardCardModel.of(snap(1), 0).canStart)
    }

    @Test fun anApprovalIsPendingWhileItsCardIsInTheChatThenShowsHowItEnded() {
        val s = snap(1, "done", listOf(card("a", 1, "done", approvals = listOf("ap1"), agent = "Fiscale"), card("b", 2, "done")))
        assertEquals(BoardCardModel.Approval.PENDING, BoardCardModel.of(s, 0, pending = setOf("ap1")).cards[0].approval)
        assertEquals(BoardCardModel.Approval.DENIED, BoardCardModel.of(s, 0, outcomes = mapOf("ap1" to "denied")).cards[0].approval)
        assertEquals(BoardCardModel.Approval.EXPIRED, BoardCardModel.of(s, 0, outcomes = mapOf("ap1" to "expired")).cards[0].approval)
        assertEquals(BoardCardModel.Approval.DONE, BoardCardModel.of(s, 0, outcomes = mapOf("ap1" to "done")).cards[0].approval)
        // not pending and no outcome entry known: it never claims an answer nobody gave
        assertEquals(BoardCardModel.Approval.UNKNOWN, BoardCardModel.of(s, 0, pending = emptySet()).cards[0].approval)
        assertEquals(BoardCardModel.Approval.NONE, BoardCardModel.of(s, 0).cards[1].approval)
        assertEquals("Fiscale", BoardCardModel.of(s, 0).cards[0].agent)
    }

    @Test fun openWhileLiveCollapsedWhenFinishedAndThePersonsChoiceWins() {
        val live = BoardCardModel.of(snap(1), 0)
        val done = BoardCardModel.of(snap(2, "done"), 0)
        assertTrue(BoardCardModel.isOpen(live, null)); assertFalse(BoardCardModel.isOpen(done, null))
        assertTrue(BoardCardModel.isOpen(done, true)); assertFalse(BoardCardModel.isOpen(live, false))
    }

    @Test fun theHighestRevWins() {
        val a = BoardUi.received(BoardUi(), snap(5), 100)
        val b = BoardUi.received(a, snap(4, "done"), 200)         // older: ignored
        assertEquals(5, b.snapshots["bg1"]!!.rev); assertEquals(100L, b.receivedAt["bg1"])
        val c = BoardUi.received(b, snap(6, "done"), 300)
        assertEquals("done", c.snapshots["bg1"]!!.state)
        assertEquals(emptyList(), BoardUi.live(c))
        assertEquals(listOf("bg1"), BoardUi.live(a))
    }

    // ── the view model ──────────────────────────────────────────────────────

    private val history = FakeHistory()
    private val sockets = mutableListOf<FakeSocket>()

    private fun vm() = ConversationViewModel(
        source = history,
        cache = InMemoryChatCache(),
        bus = ConversationBus(),
        connect = { h -> FakeSocket().also { sockets += it; it.send(h) } },
        hello = { sid -> ClientMessage.Hello(deviceId = "d", appVersion = "t", tts = false, sessionId = sid) },
        readAttachment = { a -> AttachmentBytes(a.name, a.mime, ByteArray(0)) },
        reasoningModel = null,
        texts = ConversationViewModel.Texts("closed", "no actions", "offline"),
        describe = { it.message ?: "error" },
    )

    @Test fun liveBoardUpdatesDrawWithoutReloadingTheChat() = runTest {
        history.conversations["c1"] = conv("c1")
        history.pages["c1"] = listOf(msg("a1", "assistant", "Two questions.", seq = 2))
        history.turnStates["c1"] = TurnStatus("c1", "done", lastSeq = 2, bgPending = 1)
        val v = vm()
        v.open("c1")
        val sock = sockets.single()
        val asked = history.turnStateCalls
        sock.emit(ServerMessage.ConversationUpdated("c1", "board_update", boardId = "bg1", board = snap(2)))
        sock.emit(ServerMessage.ConversationUpdated("c1", "board_update", boardId = "bg1", board = snap(1, "planning")))   // stale
        assertEquals(2, v.boards.value.snapshots["bg1"]!!.rev)
        assertEquals("running", v.boards.value.snapshots["bg1"]!!.state)
        assertEquals(asked, history.turnStateCalls)             // no «what is new» call per card change
        // the work ends: the poll that is still scheduled sees nothing pending and stops (runTest would wait for it)
        history.turnStates["c1"] = TurnStatus("c1", "done", lastSeq = 2, bgPending = 0)
    }

    @Test fun aReopenedChatReadsItsBoardOnce() = runTest {
        history.conversations["c1"] = conv("c1")
        history.boardTasks["bg1"] = BoardTask("bg1", "done", snap(7, "done"))
        val v = vm()
        v.ensureBoard("bg1"); v.ensureBoard("bg1")
        assertEquals(listOf("bg1"), history.boardReads)
        assertEquals("done", v.boards.value.snapshots["bg1"]!!.state)
        // a gone task (404) leaves the stored text and is asked again on a later draw
        v.ensureBoard("bg9"); v.ensureBoard("bg9")
        assertEquals(listOf("bg1", "bg9", "bg9"), history.boardReads)
        assertNull(v.boards.value.snapshots["bg9"])
    }

    @Test fun theThreeControlsCallTheServerAndDrawItsAnswer() = runTest {
        history.boardTasks["bg1"] = BoardTask("bg1", "running", snap(9))
        val v = vm()
        v.stopBoardCard("bg1", "k2"); v.startBoard("bg1"); v.stopBoard("bg1")
        assertEquals(listOf("card:bg1:k2", "start:bg1", "stop:bg1"), history.boardCalls)
        assertEquals(9, v.boards.value.snapshots["bg1"]!!.rev)
    }
}
