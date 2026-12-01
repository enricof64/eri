// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.conversation.ChatSources
import io.github.enricof64.eri.chat.conversation.ConversationReducer
import io.github.enricof64.eri.chat.conversation.ConversationState
import io.github.enricof64.eri.chat.conversation.ConversationViewModel
import io.github.enricof64.eri.chat.conversation.NowLine
import io.github.enricof64.eri.chat.conversation.Role
import io.github.enricof64.eri.chat.conversation.StepTimeline
import io.github.enricof64.eri.chat.data.AttachmentBytes
import io.github.enricof64.eri.chat.data.ConversationBus
import io.github.enricof64.eri.chat.data.InMemoryChatCache
import io.github.enricof64.eri.shared.history.BrainDocument
import io.github.enricof64.eri.shared.history.BrainDocumentChunk
import io.github.enricof64.eri.shared.history.ChatSource
import io.github.enricof64.eri.shared.history.ChatStep
import io.github.enricof64.eri.shared.history.ConversationPage
import io.github.enricof64.eri.shared.history.HistoryMessage
import io.github.enricof64.eri.shared.history.TurnStatus
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.model.ServerMessage
import io.github.enricof64.eri.shared.model.WsCodec
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.UnconfinedTestDispatcher
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.setMain
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlin.test.AfterTest
import kotlin.test.BeforeTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertIs
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** SPEC §153: results live in an open chat, visible progress, sources at the passage. Fictional data. */
@OptIn(ExperimentalCoroutinesApi::class)
class ChatLiveTest {

    @BeforeTest fun setUp() { Dispatchers.setMain(UnconfinedTestDispatcher()) }
    @AfterTest fun tearDown() { Dispatchers.resetMain() }

    private fun ConversationState.apply(vararg m: ServerMessage) = m.fold(this) { s, msg -> ConversationReducer.onServer(s, msg) }

    // ── §153.1 ──────────────────────────────────────────────────────────────

    @Test fun serverTurnsAreRecognised() {
        assertTrue(TurnStatus.isServerTurn("job-1a2b"))
        assertTrue(TurnStatus.isServerTurn("approval-x"))
        assertTrue(TurnStatus.isServerTurn("research-y"))
        assertFalse(TurnStatus.isServerTurn("w123"))
        assertFalse(TurnStatus.isServerTurn(null))
    }

    @Test fun aJobContinuationStartedInTheChatOnScreenIsShownLive() {
        val s = ConversationState(conversation = conv("c1")).apply(ServerMessage.TurnStarted("job-1", "c1"))
        assertTrue(s.busy)
        assertEquals("job-1", s.turnId)
        assertTrue(s.messages.none { it.role == Role.USER }, "it answers an entry already in the history")
        val other = ConversationState(conversation = conv("c1")).apply(ServerMessage.TurnStarted("job-1", "c2"))
        assertFalse(other.busy)
    }

    @Test fun attachingToAServerTurnAddsNoUserBubbleAndKeepsItsAge() {
        val st = TurnStatus("c1", TurnStatus.STREAMING, "job-9", text = "", userText = "[Lavoro in background finito] …",
            ageMs = 130_000)
        val s = ConversationReducer.attached(ConversationState(conversation = conv("c1")), st, nowMs = 1_000_000)
        assertTrue(s.messages.none { it.role == Role.USER })
        assertEquals(1_000_000 - 130_000L, s.turnStartedAt)
        val mine = ConversationReducer.attached(ConversationState(conversation = conv("c1")),
            TurnStatus("c1", TurnStatus.STREAMING, "w1", userText = "ciao"), nowMs = 5)
        assertEquals(listOf(Role.USER, Role.ASSISTANT), mine.messages.map { it.role })
        assertEquals(5L, mine.turnStartedAt)
    }

    @Test fun theBackgroundResultEntryIsASystemChip() {
        val m = ConversationReducer.fromArchive(HistoryMessage(id = "n1", seq = 7, role = "user", kind = "background_result",
            content = "[Lavoro in background finito] «canone» (job x): done.",
            event = buildJsonObject { put("title", JsonPrimitive("Estrai il canone")) }))
        assertTrue(m.backgroundResult)
        assertEquals("Estrai il canone", m.eventTitle)
        assertEquals(7, m.seq)
        assertFalse(ConversationReducer.fromArchive(msg("u1", "user", "ciao")).backgroundResult)
    }

    @Test fun shownSeqAndAReloadThatKeepsTheStreamingTurn() {
        val c = conv("c1")
        val start = ConversationReducer.loaded(ConversationState(), ConversationPage(c, listOf(msg("a", "assistant", "x", seq = 3))))
        assertEquals(3, ConversationReducer.shownSeq(start))
        val live = start.apply(ServerMessage.TurnStarted("job-1", "c1"), ServerMessage.TextDelta("job-1", "Il canone"))
        val page = ConversationPage(c, listOf(msg("a", "assistant", "x", seq = 3),
            HistoryMessage(id = "n", seq = 4, role = "user", kind = "background_result", content = "[Lavoro in background finito]")))
        val after = ConversationReducer.loadedKeepingLive(live, page)
        assertEquals(listOf("a", "n"), after.messages.take(2).map { it.id })
        assertEquals("Il canone", after.messages.last().text)
        assertTrue(after.messages.last().streaming)
        assertEquals(4, ConversationReducer.shownSeq(after))
    }

    @Test fun conversationUpdatedIsDecoded() {
        val m = WsCodec.decodeServer("""{"type":"conversation_updated","conversation_id":"c1","reason":"background_result","message_id":"m1","seq":4}""")
        val u = assertIs<ServerMessage.ConversationUpdated>(m)
        assertEquals("c1", u.conversationId)
        assertEquals("background_result", u.reason)
    }

    @Test fun turnStatusCarriesTheLiveFields() {
        val st = io.github.enricof64.eri.shared.model.BrainJson.decodeFromString(TurnStatus.serializer(),
            """{"conversation_id":"c1","status":"done","last_seq":9,"bg_pending":1,"age_ms":0}""")
        assertEquals(9, st.lastSeq)
        assertEquals(1, st.bgPending)
    }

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

    @Test fun aChatWithNoBackgroundWorkOpensNoSocket() = runTest {
        history.conversations["c1"] = conv("c1")
        val v = vm()
        v.open("c1")
        assertTrue(sockets.isEmpty())
        assertFalse(v.state.value.busy)
    }

    @Test fun aChatWithBackgroundWorkListensAndShowsTheResultWhenItArrives() = runTest {
        history.conversations["c1"] = conv("c1")
        history.pages["c1"] = listOf(msg("a1", "assistant", "Avvio l'estrazione.", seq = 2))
        history.turnStates["c1"] = TurnStatus("c1", "done", lastSeq = 2, bgPending = 1)
        val v = vm()
        v.open("c1")
        // background work pending: the socket is open and knows what is on screen
        val sock = sockets.single()
        assertTrue(sock.sent.any { it is ClientMessage.View && it.conversationId == "c1" && it.visible })
        // the job's report lands: the server says so, the chat reloads
        history.pages["c1"] = history.pages["c1"]!! + msg("r1", "assistant", "Resoconto: canone 40 €.", seq = 3)
        history.turnStates["c1"] = TurnStatus("c1", "done", lastSeq = 3, bgPending = 0)
        sock.emit(ServerMessage.ConversationUpdated("c1", "background_task", "r1"))
        assertEquals(listOf("a1", "r1"), v.state.value.messages.map { it.id })
        // another chat's update changes nothing here
        sock.emit(ServerMessage.ConversationUpdated("c2", "background_task"))
        assertEquals(2, v.state.value.messages.size)
    }

    // ── §153.2 ──────────────────────────────────────────────────────────────

    @Test fun argsHintPicksWhatAPersonReads() {
        assertEquals("offerta luce", StepTimeline.argsHint("query='offerta luce' limit=5"))
        assertEquals("Contratto.pdf", StepTimeline.argsHint("action=read path=/Progetti/Contratto.pdf offset=3500"))
        assertEquals("example.org", StepTimeline.argsHint("url=https://www.example.org/a?b"))
        assertEquals("", StepTimeline.argsHint(null))
    }

    @Test fun nowLineFollowsTheSameRulesAsTheWeb() {
        val tool = ChatStep(id = "s1", kind = ChatStep.TOOL, name = "project_files", status = "running", args = "path=/X/Contratto.pdf")
        assertEquals(NowLine(NowLine.Kind.TOOL, tool = "project_files", detail = "Contratto.pdf"),
            StepTimeline.nowLine(listOf(tool), null, false, false))
        assertEquals("parte 2/3", StepTimeline.nowLine(listOf(tool.copy(detail = "parte 2/3")), null, false, false).detail)
        assertEquals(NowLine(NowLine.Kind.STATUS, text = "Estrazione in corso: 3/7 documenti…"),
            StepTimeline.nowLine(listOf(tool), "Estrazione in corso: 3/7 documenti…", true, false))
        assertEquals(NowLine.Kind.THINK, StepTimeline.nowLine(listOf(ChatStep(kind = ChatStep.REASONING, status = "running", text = "a\nb")),
            null, false, false).kind)
        assertEquals(NowLine.Kind.WAIT, StepTimeline.nowLine(emptyList(), null, false, false).kind)
    }

    @Test fun aStepMakesTheStatusStale() {
        val s = ConversationReducer.userTurn(ConversationState(conversation = conv("c1")), "t1", "ciao", nowMs = 42)
        assertEquals(42L, s.turnStartedAt)
        val a = s.apply(ServerMessage.Status("t1", "Estrazione in corso: 1/7 documenti…"))
        assertTrue(a.statusFresh)
        val b = a.apply(ServerMessage.Step("t1", ChatStep(id = "s", kind = ChatStep.TOOL, name = "ask_brain", status = "running")))
        assertFalse(b.statusFresh)
    }

    @Test fun turnLengths() {
        assertEquals("2m 10s", StepTimeline.fmtTurn(130_000.0))
        assertEquals("8 s", StepTimeline.fmtTurn(8_000.0))
        assertEquals("1h 02m", StepTimeline.fmtTurn(3_725_000.0))
        assertEquals("", StepTimeline.fmtTurn(null))
        assertEquals("2:10", StepTimeline.fmtElapsed(130_000))
        assertEquals("1:02:05", StepTimeline.fmtElapsed(3_725_000))
        val m = ConversationReducer.fromArchive(HistoryMessage(id = "a", role = "assistant",
            timings = buildJsonObject { put("total", JsonPrimitive(130000)) }))
        assertEquals(130_000.0, m.totalMs)
    }

    // ── §153.3 ──────────────────────────────────────────────────────────────

    private val doc = BrainDocument("Offerta", listOf(BrainDocumentChunk("Intestazione", 0), BrainDocumentChunk("  ", 1),
        BrainDocumentChunk("Il canone\nmensile è 40 €", 7)))

    @Test fun aSourceOpensAtItsQuote() {
        val at = ChatSources.locate(doc, ChatSource(n = 1, kind = ChatSource.KIND_BRAIN, docId = "d", quote = "canone mensile"))
        assertTrue(at.atQuote)
        assertEquals("canone\nmensile", at.text.substring(at.hitStart, at.hitEnd))
        assertEquals(doc.text, at.text)
    }

    @Test fun aSourceOpensAtItsChunkWithoutAQuote() {
        val at = ChatSources.locate(doc, ChatSource(n = 1, kind = ChatSource.KIND_BRAIN, docId = "d", chunk = 7))
        assertFalse(at.atQuote)
        assertEquals("Il canone\nmensile è 40 €", at.text.substring(at.hitStart, at.hitEnd))
        val none = ChatSources.locate(doc, ChatSource(n = 1, kind = ChatSource.KIND_BRAIN, docId = "d"))
        assertEquals(-1, none.hitStart)
        assertNull(ChatSources.quoteRegex("ab"))
    }

    @Test fun sourcePositionFieldsAreDecoded() {
        val s = io.github.enricof64.eri.shared.model.BrainJson.decodeFromString(ChatSource.serializer(),
            """{"n":1,"kind":"brain","doc_id":"paperless:1","chunk":4,"page":2,"quote":"canone"}""")
        assertEquals(4, s.chunk)
        assertEquals(2, s.page)
        assertEquals("canone", s.quote)
    }
}
