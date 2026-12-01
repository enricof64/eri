// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.conversation.ConversationReducer
import io.github.enricof64.eri.chat.conversation.ConversationState
import io.github.enricof64.eri.chat.conversation.Role
import io.github.enricof64.eri.chat.conversation.UiMessage
import io.github.enricof64.eri.chat.voice.ComposerVoice
import io.github.enricof64.eri.chat.voice.PrimaryAction
import io.github.enricof64.eri.chat.data.AttachmentBytes
import io.github.enricof64.eri.chat.data.AttachmentRules
import io.github.enricof64.eri.shared.history.ConversationPage
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.model.ServerMessage
import io.github.enricof64.eri.shared.model.Timings
import io.github.enricof64.eri.shared.model.ToolTiming
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

class ConversationReducerTest {

    private fun ConversationState.apply(vararg m: ServerMessage) = m.fold(this) { s, msg -> ConversationReducer.onServer(s, msg) }

    @Test fun streamsDeltasIntoTheTurnThenCompletesWithToolTimings() {
        val s = ConversationReducer.userTurn(ConversationState(), "t1", "hello")
            .apply(ServerMessage.Status("t1", "searching"), ServerMessage.TextDelta("t1", "Hi "), ServerMessage.TextDelta("t1", "Bob"))
        assertEquals("searching", s.status)
        assertEquals(listOf(Role.USER, Role.ASSISTANT), s.messages.map { it.role })
        assertEquals("Hi Bob", s.messages.last().text)
        assertTrue(s.messages.last().streaming)

        val tools = listOf(ToolTiming("ask_brain", 120.0, true, source = "memories", results = 3))
        val done = s.apply(ServerMessage.TextDone("t1", "Hi Bob!"), ServerMessage.Done("t1", timings = Timings(tools = tools), messageId = "m9"))
        assertEquals("Hi Bob!", done.messages.last().text)
        assertEquals("m9", done.messages.last().id)
        assertEquals(tools, done.messages.last().toolTimings)
        assertFalse(done.busy)
    }

    @Test fun toolTimingsSurviveTheReloadFromTheArchive() {
        val tools = listOf(ToolTiming("web_search", 300.0, true))
        val s = ConversationReducer.userTurn(ConversationState(), "t1", "q").apply(ServerMessage.Done("t1", timings = Timings(tools = tools), messageId = "a1"))
        val page = ConversationPage(conv("c1"), listOf(msg("u1", "user", "q"), msg("a1", "assistant", "answer", "u1").copy(tools = listOf("web_search"))))
        assertEquals(tools, ConversationReducer.loaded(s, page).messages.last().toolTimings)
    }

    @Test fun aMessageSentWithDeepSearchKeepsItsBadgeFromTheArchive() {
        val deep = msg("u1", "user", "fotovoltaico").copy(mode = ClientMessage.Text.MODE_DEEP_RESEARCH)
        assertTrue(ConversationReducer.fromArchive(deep).deepResearch)
        assertFalse(ConversationReducer.fromArchive(msg("u2", "user", "ciao")).deepResearch)
        assertFalse(ConversationReducer.fromArchive(msg("a1", "assistant", "ok").copy(mode = "deep_research")).deepResearch)
        val live = ConversationReducer.userTurn(ConversationState(), "t1", "fotovoltaico", deepResearch = true)
        assertEquals(listOf(true, false), live.messages.map { it.deepResearch }, "the live user bubble is badged")
    }

    @Test fun aMessageSentInImageModeKeepsItsBadgeFromTheArchive() {
        val img = msg("u1", "user", "a lighthouse").copy(mode = ClientMessage.Text.MODE_IMAGE)
        assertTrue(ConversationReducer.fromArchive(img).imageMode)
        assertFalse(ConversationReducer.fromArchive(msg("u2", "user", "ciao")).imageMode)
        assertFalse(ConversationReducer.fromArchive(msg("a1", "assistant", "ok").copy(mode = "image")).imageMode)
        val live = ConversationReducer.userTurn(ConversationState(), "t1", "a lighthouse", imageMode = true)
        assertEquals(listOf(true, false), live.messages.map { it.imageMode }, "the live user bubble is badged")
    }

    @Test fun messagesOfAnotherTurnAreIgnored() {
        val s = ConversationReducer.userTurn(ConversationState(), "t1", "q")
            .apply(ServerMessage.TextDelta("other", "x"), ServerMessage.Error("other", "x", "boom"))
        assertEquals("", s.messages.last().text)
        assertTrue(s.busy)
    }

    @Test fun errorWithoutTextMarksTheBubble_withTextKeepsIt() {
        val failed = ConversationReducer.userTurn(ConversationState(), "t1", "q").apply(ServerMessage.Error("t1", "model_down", "Model unavailable"))
        assertTrue(failed.messages.last().isError)
        assertFalse(failed.busy)
        val partial = ConversationReducer.userTurn(ConversationState(), "t1", "q")
            .apply(ServerMessage.TextDelta("t1", "partial"), ServerMessage.Error(null, "x", "boom"))
        assertEquals("partial", partial.messages.last().text)
        assertFalse(partial.messages.last().isError)
    }

    @Test fun disconnectFailsOnlyATurnInFlight() {
        val idle = ConversationState()
        assertEquals(idle, ConversationReducer.disconnected(idle, "closed"))
        val busy = ConversationReducer.disconnected(ConversationReducer.userTurn(ConversationState(), "t1", "q"), "closed")
        assertEquals("closed", busy.messages.last().text)
        assertFalse(busy.busy)
    }

    @Test fun detachedTurnWaitsForReattachInsteadOfFailing() {
        val busy = ConversationReducer.userTurn(ConversationState(), "t1", "q")
            .apply(ServerMessage.TextDelta("t1", "part"))
        val away = ConversationReducer.detached(busy)
        assertTrue(away.busy && away.reattaching)
        assertEquals("part", away.messages.last().text)
        assertFalse(away.messages.last().isError)
        assertEquals(ConversationState(), ConversationReducer.detached(ConversationState()))
        val back = ConversationReducer.attached(away, io.github.enricof64.eri.shared.history.TurnStatus(
            "c1", "streaming", "t1", "part and more", ""))
        assertFalse(back.reattaching)
        assertEquals("part and more", back.messages.last().text)
        assertEquals(2, back.messages.size)
        val done = ConversationReducer.onServer(back, ServerMessage.Done("t1"))
        assertFalse(done.busy || done.reattaching)
    }

    @Test fun aLiveDeepResearchOfThisChatIsAdoptedWhenIdle() {
        val page = ConversationPage(conv("c1"), listOf(msg("u1", "user", "a"), msg("a1", "assistant", "b", "u1")))
        val idle = ConversationReducer.loaded(ConversationState(), page)
        val s = idle.apply(ServerMessage.TurnStarted("research-x", "c1"),
            ServerMessage.Status("research-x", "Cerco: faro"), ServerMessage.TextDelta("research-x", "Rapporto"))
        assertTrue(s.busy)
        assertEquals("research-x", s.turnId)
        assertEquals("Cerco: faro", s.status)
        assertEquals(3, s.messages.size)                       // no invented user bubble
        assertEquals(Role.ASSISTANT, s.messages.last().role)
        assertEquals("Rapporto", s.messages.last().text)
        assertFalse(s.apply(ServerMessage.Done("research-x")).busy)
        // another chat, another kind of turn, or our own turn running: ignored
        assertEquals(idle, idle.apply(ServerMessage.TurnStarted("research-x", "c2")))
        assertEquals(idle, idle.apply(ServerMessage.TurnStarted("followup-1", "c1")))
        val mine = ConversationReducer.userTurn(idle, "t1", "ciao")
        assertEquals(mine, mine.apply(ServerMessage.TurnStarted("research-x", "c1")))
    }

    @Test fun editCutsTheBranchAtTheEditedQuestion() {
        val page = ConversationPage(conv("c1"), listOf(msg("u1", "user", "a"), msg("a1", "assistant", "b", "u1"), msg("u2", "user", "c", "a1"), msg("a2", "assistant", "d", "u2")))
        val s = ConversationReducer.userTurn(ConversationReducer.loaded(ConversationState(), page), "t", "c'", editOf = "u2")
        assertEquals(listOf("u1", "a1"), s.messages.take(2).map { it.id })
        assertEquals("c'", s.messages[2].text)
        assertEquals("a1", s.messages[2].parentId)
        assertEquals(4, s.messages.size)
        assertEquals("root", ConversationReducer.editParent(ConversationReducer.fromArchive(msg("u1", "user", "a"))))
    }

    @Test fun smallFilesInOneMessage_bigOnesInChunksUnderOneMegabyte() {
        val small = AttachmentRules.messages("t", AttachmentBytes("a.txt", "text/plain", ByteArray(10)))
        assertTrue(small.single() is ClientMessage.File)
        val big = AttachmentRules.messages("t", AttachmentBytes("b.pdf", "application/pdf", ByteArray(2_000_000)))
        assertTrue(big.first() is ClientMessage.FileStart && big.last() is ClientMessage.FileEnd)
        val chunks = big.filterIsInstance<ClientMessage.FileChunk>()
        assertEquals(3, chunks.size)
        assertTrue(chunks.all { kotlin.io.encoding.Base64.decode(it.dataB64).size <= 1_000_000 })
        assertEquals(2_000_000L, (big.first() as ClientMessage.FileStart).size)
    }

    // ── lost connection → retry (SPEC §16.8) ────────────────────────────────

    @Test fun aLostConnectionKeepsTheTurnForRetryAndRetryShowsItRunningAgain() {
        val running = ConversationReducer.detached(ConversationReducer.userTurn(ConversationState(), "t1", "hi Bob"))
        assertTrue(running.reattaching)

        val lost = ConversationReducer.connectionLost(running, "lost")
        assertEquals("t1", lost.lostTurnId)
        assertFalse(lost.busy || lost.reattaching)
        val bubble = lost.messages.last()
        assertTrue(bubble.connectionLost && bubble.isError)
        assertEquals("lost", bubble.text)

        val again = ConversationReducer.retrying(lost)
        assertTrue(again.busy && again.reattaching)
        assertEquals("t1", again.turnId)
        assertEquals(null, again.lostTurnId)
        val b = again.messages.last()
        assertTrue(b.streaming && !b.isError && !b.connectionLost && b.text.isEmpty())
    }

    @Test fun aLostConnectionKeepsTheTextWrittenSoFar() {
        val s = ConversationReducer.userTurn(ConversationState(), "t1", "hi").let {
            ConversationReducer.onServer(it, ServerMessage.TextDelta("t1", "Half"))
        }
        val lost = ConversationReducer.connectionLost(ConversationReducer.detached(s), "lost")
        assertEquals("Half", lost.messages.last().text)
        assertTrue(lost.messages.last().connectionLost)
        assertEquals("Half", ConversationReducer.retrying(lost).messages.last().text)
    }

    @Test fun reloadingTheConversationClearsALostTurn() {
        val lost = ConversationReducer.connectionLost(ConversationReducer.detached(
            ConversationReducer.userTurn(ConversationState(conversation = conv("c1")), "t1", "hi")), "lost")
        val page = ConversationPage(conv("c1"), listOf(msg("u1", "user", "hi", seq = 1), msg("a1", "assistant", "hello", "u1", seq = 2)))
        val s = ConversationReducer.loaded(lost, page)
        assertEquals(null, s.lostTurnId)
        assertTrue(s.messages.none { it.connectionLost || it.isError })
    }

    @Test fun anErrorWithoutTurnIdDuringARegenerateClearsTheThinkingBubble() {
        val base = ConversationReducer.loaded(ConversationState(), ConversationPage(conv("c1"), listOf(msg("u1", "user", "q"), msg("a1", "assistant", "answer", "u1"))))
        val regenState = ConversationReducer.regenerating(base, "a1")
        assertTrue(ConversationReducer.running(regenState))
        val failed = ConversationReducer.onServer(regenState, ServerMessage.Error(null, "history.not_found", "not found"))
        assertFalse(failed.busy)
        assertTrue(failed.messages.none { it.streaming })
        val lastMsg = failed.messages.last()
        assertTrue(lastMsg.isError)
        assertEquals("not found", lastMsg.text)
        assertFalse(ConversationReducer.stale(failed))
        assertFalse(ConversationReducer.running(failed))
    }

    @Test fun aBubbleLeftStreamingIsStaleAndKeepsStopVisible() {
        val s = ConversationState(busy = false, messages = listOf(
            UiMessage("a1", Role.ASSISTANT, "", streaming = true)
        ))
        assertTrue(ConversationReducer.stale(s))
        assertTrue(ConversationReducer.running(s))
        assertEquals(PrimaryAction.STOP, ComposerVoice.primary("", false, ConversationReducer.running(s), true).action)
    }

    @Test fun aTrackedTurnIsNotStale() {
        val s = ConversationReducer.userTurn(ConversationState(), "t1", "hi")
        assertFalse(ConversationReducer.stale(s))
        assertTrue(ConversationReducer.running(s))
    }

    @Test fun failWithATurnIdStillTouchesOnlyThatTurn() {
        val base = ConversationState(messages = listOf(
            UiMessage("a1", Role.ASSISTANT, "", streaming = true, turnId = "t1"),
            UiMessage("a2", Role.ASSISTANT, "", streaming = true, turnId = "t2")
        ))
        val failed = ConversationReducer.fail(base, "t1", "error")
        assertEquals("error", failed.messages[0].text)
        assertFalse(failed.messages[0].streaming)
        assertTrue(failed.messages[1].streaming)
        assertEquals("", failed.messages[1].text)
    }
}
