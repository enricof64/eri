// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.conversation.ChatSources
import io.github.enricof64.eri.chat.conversation.ConversationEvent
import io.github.enricof64.eri.chat.conversation.ConversationReducer
import io.github.enricof64.eri.chat.conversation.ConversationState
import io.github.enricof64.eri.chat.conversation.ConversationViewModel
import io.github.enricof64.eri.chat.conversation.MemoryChatPrefsStore
import io.github.enricof64.eri.chat.conversation.SourceAction
import io.github.enricof64.eri.chat.conversation.StepTimeline
import io.github.enricof64.eri.chat.conversation.TimelineRow
import io.github.enricof64.eri.chat.data.AttachmentBytes
import io.github.enricof64.eri.chat.data.ConversationBus
import io.github.enricof64.eri.chat.data.InMemoryChatCache
import io.github.enricof64.eri.shared.history.BrainDocument
import io.github.enricof64.eri.shared.history.BrainDocumentChunk
import io.github.enricof64.eri.shared.history.ChatPrefs
import io.github.enricof64.eri.shared.history.ChatSource
import io.github.enricof64.eri.shared.history.ChatStep
import io.github.enricof64.eri.shared.history.HistoryMessage
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.model.ServerMessage
import io.github.enricof64.eri.shared.model.WsCodec
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.flow.toList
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
import kotlin.test.assertIs
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** Citations, the reasoning block and the «Mostra il ragionamento» preference (SPEC §37). */
@OptIn(ExperimentalCoroutinesApi::class)
class CitationsThinkingTest {

    @BeforeTest fun setUp() { Dispatchers.setMain(UnconfinedTestDispatcher()) }
    @AfterTest fun tearDown() { Dispatchers.resetMain() }

    private fun ConversationState.apply(vararg m: ServerMessage) = m.fold(this) { s, msg -> ConversationReducer.onServer(s, msg) }
    private val web = ChatSource(n = 1, kind = "web", title = "Ricetta del pane", url = "https://www.example.org/pane", domain = "example.org")
    private val doc = ChatSource(n = 2, kind = "brain", title = "Bolletta luce", docId = "paperless:12", source = "paperless",
        link = "https://paperless.example/documents/12/details", userId = "alice")

    // ── reasoning_delta (SPEC §37.2) ────────────────────────────────────────

    @Test fun reasoningDeltasAppendToTheirStepAndTheFinalStepReplacesIt() {
        val s = ConversationReducer.userTurn(ConversationState(), "t1", "perché?").apply(
            ServerMessage.Step("t1", ChatStep(id = "r1", kind = ChatStep.REASONING, status = "running")),
            ServerMessage.ReasoningDelta("t1", "r1", "Prima "),
            ServerMessage.ReasoningDelta("t1", "r1", "riga\nSeconda"),
            ServerMessage.Step("t1", ChatStep(id = "s1", kind = ChatStep.TOOL, name = "web_search", status = "running")),
        )
        val steps = s.messages.last().steps
        assertEquals("Prima riga\nSeconda", steps.first().text)
        assertEquals("running", steps.first().status)
        assertEquals("Seconda", StepTimeline.lastLine(steps.first().text.orEmpty()))
        val done = s.apply(
            ServerMessage.Step("t1", ChatStep(id = "r1", kind = ChatStep.REASONING, status = "ok", ms = 2100.0, text = "Prima riga\nSeconda.")),
            // a late delta does not touch a finished step
            ServerMessage.ReasoningDelta("t1", "r1", " ancora"),
        )
        val r = done.messages.last().steps.first()
        assertEquals("ok", r.status)
        assertEquals("Prima riga\nSeconda.", r.text)
        assertEquals(listOf(ChatStep.REASONING, ChatStep.TOOL), done.messages.last().steps.map { it.kind })
    }

    @Test fun aDeltaBeforeItsStepStartsARunningReasoningStep() {
        val steps = StepTimeline.appendReasoning(emptyList(), "r2", "Hmm")
        assertEquals(ChatStep(id = "r2", kind = ChatStep.REASONING, status = "running", text = "Hmm"), steps.single())
        assertEquals(steps, StepTimeline.appendReasoning(steps, "r2", ""))
        // an empty id goes to the last running reasoning step
        assertEquals("Hmm…", StepTimeline.appendReasoning(steps, "", "…").single().text)
        // a delta for a tool step is ignored
        val tool = listOf(ChatStep(id = "x", kind = ChatStep.TOOL, status = "running"))
        assertEquals(tool, StepTimeline.appendReasoning(tool, "x", "?"))
    }

    @Test fun reasoningDeltaComesOffTheWire() {
        val m = assertIs<ServerMessage.ReasoningDelta>(
            WsCodec.decodeServer("""{"type":"reasoning_delta","turn_id":"t9","id":"r1","delta":"Penso…","extra":true}"""))
        assertEquals("t9", m.turnId)
        assertEquals("r1", m.id)
        assertEquals("Penso…", m.delta)
    }

    @Test fun hiddenReasoningDropsOnlyTheReasoningRows() {
        val steps = listOf(
            ChatStep(id = "r1", kind = ChatStep.REASONING, status = "ok", ms = 1000.0, text = "x"),
            ChatStep(id = "a", kind = ChatStep.TOOL, name = "web_search", status = "ok"),
        )
        assertEquals(listOf("Reasoning", "Tool"), StepTimeline.rows(steps).map { it::class.simpleName })
        assertIs<TimelineRow.Tool>(StepTimeline.rows(steps, reasoning = false).single())
    }

    // ── sources (SPEC §37.1) ────────────────────────────────────────────────

    @Test fun doneCarriesTheSourcesAndTheArchiveKeepsThem() {
        val s = ConversationReducer.userTurn(ConversationState(), "t1", "pane?").apply(
            ServerMessage.TextDelta("t1", "Farina [1] e lievito [2]."),
            ServerMessage.Done("t1", messageId = "m1", sources = listOf(web, doc)),
        )
        assertEquals(listOf(1, 2), s.messages.last().sources.map { it.n })
        val archived = ConversationReducer.fromArchive(HistoryMessage(id = "m1", role = "assistant", content = "x [1]", sources = listOf(web)))
        assertEquals(listOf(web), archived.sources)
        assertEquals(emptyList<ChatSource>(), ConversationReducer.fromArchive(HistoryMessage(id = "old", content = "x")).sources)
    }

    @Test fun aSourceOpensTheBrowserOrTheDocument() {
        assertEquals(SourceAction.OpenUrl("https://www.example.org/pane"), ChatSources.action(web))
        assertEquals(SourceAction.OpenDocument("paperless:12", "alice"), ChatSources.action(doc))
        assertEquals(SourceAction.OpenUrl(doc.link!!), ChatSources.action(doc.copy(docId = null)))
        assertEquals(SourceAction.None, ChatSources.action(web.copy(url = "javascript:alert(1)")))
        assertEquals(SourceAction.None, ChatSources.action(ChatSource(n = 3, kind = "brain")))
    }

    @Test fun chipsShowADomainLetterAndAShortTitle() {
        assertEquals("example.org", ChatSources.domain(web))
        assertEquals("E", ChatSources.badge(web))
        assertEquals("news.site.it", ChatSources.domain(ChatSource(n = 1, url = "https://www.news.site.it:443/a?b")))
        assertEquals("paperless", ChatSources.domain(doc))
        assertEquals("P", ChatSources.badge(doc))
        assertEquals("abcd…", ChatSources.shortTitle("abcdefgh", max = 5))
        assertEquals(setOf(1, 2), ChatSources.numbers(listOf(web, doc, ChatSource(n = 0))))
    }

    // ── view model: preference and Brain documents ──────────────────────────

    private fun vm(history: FakeHistory, prefs: MemoryChatPrefsStore = MemoryChatPrefsStore()) = ConversationViewModel(
        source = history, cache = InMemoryChatCache(), bus = ConversationBus(),
        connect = { h -> FakeSocket().also { it.send(h) } },
        hello = { sid -> ClientMessage.Hello(deviceId = "d", appVersion = "t", tts = false, sessionId = sid) },
        readAttachment = { a -> AttachmentBytes(a.name, a.mime, ByteArray(0)) },
        reasoningModel = null,
        texts = ConversationViewModel.Texts("closed", "no actions", "offline", sourceUnavailable = "Impossibile aprire la fonte."),
        describe = { it.message ?: "error" },
        chatPrefsStore = prefs,
    )

    @Test fun showThinkingIsLoadedCachedAndPut() = runTest {
        val history = FakeHistory().apply { prefs = ChatPrefs(showThinking = false) }
        val store = MemoryChatPrefsStore()
        val v = vm(history, store)
        assertFalse(v.showThinking.value)
        assertEquals(false, store.showThinking())
        v.setShowThinking(true)
        assertTrue(v.showThinking.value)
        assertEquals(listOf(true), history.prefsPuts)
        assertEquals(true, history.prefs?.showThinking)
    }

    @Test fun anOlderServerKeepsTheCachedChoiceAndAFailedPutIsUndone() = runTest {
        val history = FakeHistory().apply { prefs = null }
        val v = vm(history, MemoryChatPrefsStore(false))
        assertFalse(v.showThinking.value)
        val events = mutableListOf<ConversationEvent>()
        val job = launch(UnconfinedTestDispatcher(testScheduler)) { v.events.toList(events) }
        v.setShowThinking(true)
        assertFalse(v.showThinking.value)
        assertEquals(1, events.filterIsInstance<ConversationEvent.Notice>().size)
        job.cancel()
    }

    @Test fun aBrainSourceIsShownInTheAppAndFallsBackToItsLink() = runTest {
        val history = FakeHistory().apply {
            documents["paperless:12"] = BrainDocument(title = "Bolletta", chunks = listOf(BrainDocumentChunk("Totale 42 €"), BrainDocumentChunk("Scadenza")))
        }
        val v = vm(history)
        val events = mutableListOf<ConversationEvent>()
        val job = launch(UnconfinedTestDispatcher(testScheduler)) { v.events.toList(events) }

        v.openSource(doc)
        assertEquals(listOf<Pair<String, String?>>("paperless:12" to "alice"), history.documentCalls.toList())
        val p = v.sourcePreview.value!!
        assertFalse(p.loading)
        assertEquals("Bolletta", p.title)
        assertEquals("Totale 42 €\n\nScadenza", p.text)
        assertEquals(doc.link, p.link)
        v.closeSourcePreview()
        assertNull(v.sourcePreview.value)

        // not found: its own app opens instead
        v.openSource(doc.copy(docId = "paperless:99"))
        assertNull(v.sourcePreview.value)
        assertEquals(ConversationEvent.OpenUrl(doc.link!!), events.last())
        // … and without a link a notice says so
        v.openSource(doc.copy(docId = "paperless:99", link = null))
        assertEquals(ConversationEvent.Notice("Impossibile aprire la fonte."), events.last())
        // a web source goes to the browser
        v.openSource(web)
        assertEquals(ConversationEvent.OpenUrl(web.url!!), events.last())
        job.cancel()
    }
}
