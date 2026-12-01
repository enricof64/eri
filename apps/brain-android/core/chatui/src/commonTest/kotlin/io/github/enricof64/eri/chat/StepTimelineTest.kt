// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.conversation.ConversationReducer
import io.github.enricof64.eri.chat.conversation.ConversationState
import io.github.enricof64.eri.chat.conversation.StepTimeline
import io.github.enricof64.eri.chat.conversation.TimelineRow
import io.github.enricof64.eri.chat.conversation.Waiting
import io.github.enricof64.eri.shared.history.ChatStep
import io.github.enricof64.eri.shared.history.HistoryMessage
import io.github.enricof64.eri.shared.model.ServerMessage
import io.github.enricof64.eri.shared.model.WsCodec
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertIs
import kotlin.test.assertTrue

class StepTimelineTest {

    private fun tool(id: String, name: String, status: String = "ok") = ChatStep(id = id, kind = ChatStep.TOOL, name = name, status = status)
    private fun ConversationState.apply(vararg m: ServerMessage) = m.fold(this) { s, msg -> ConversationReducer.onServer(s, msg) }

    @Test fun consecutiveCallsOfOneToolAreGroupedInOrder() {
        val rows = StepTimeline.rows(listOf(
            ChatStep(id = "r1", kind = ChatStep.REASONING, ms = 2600.0, text = "Plan."),
            tool("a", "update_task"), tool("b", "update_task", "error"),
            ChatStep(id = "t2", kind = ChatStep.TEXT, text = "Almost done."),
            tool("c", "update_task"), tool("d", "task_list"),
            ChatStep(id = "loop-update_task", kind = ChatStep.LOOP, tool = "update_task", count = 3),
            ChatStep(id = "x", kind = "unknown"),
        ))
        assertEquals(listOf("Reasoning", "Tool", "Text", "Tool", "Tool", "Loop"), rows.map { it::class.simpleName })
        val first = assertIs<TimelineRow.Tool>(rows[1])
        assertEquals(2, first.count)
        assertTrue(first.error)
        assertEquals(3, assertIs<TimelineRow.Loop>(rows[5]).count)
    }

    @Test fun applyReplacesAStepById() {
        val l = StepTimeline.apply(StepTimeline.apply(emptyList(), tool("s1", "web_search", "running")), tool("s1", "web_search"))
        assertEquals(listOf("ok"), l.map { it.status })
        assertEquals(l, StepTimeline.apply(l, ChatStep(id = "z", kind = "weird")))
    }

    @Test fun formatting() {
        assertEquals(1, StepTimeline.seconds(200.0))
        assertEquals(3, StepTimeline.seconds(3400.0))
        assertEquals("350 ms", StepTimeline.duration(350.0))
        assertEquals("1.2 s", StepTimeline.duration(1234.0))
        assertEquals("", StepTimeline.duration(null))
        assertEquals("update task", StepTimeline.pretty("update_task"))
    }

    @Test fun liveStepsGoOnTheTurnAndAnInterimTextLeavesTheBubble() {
        val s = ConversationReducer.userTurn(ConversationState(), "t1", "tasks?").apply(
            ServerMessage.TextDelta("t1", "Checking."),
            ServerMessage.Step("t1", ChatStep(id = "t1", kind = ChatStep.TEXT, text = "Checking.")),
            ServerMessage.Step("t1", tool("s1", "task_list", "running")),
            ServerMessage.Step("t1", tool("s1", "task_list")),
            ServerMessage.TextDelta("t1", "One task."),
            // replayed on attach: must not clear the text again
            ServerMessage.Step("t1", ChatStep(id = "t1", kind = ChatStep.TEXT, text = "Checking."), replay = true),
        )
        val a = s.messages.last()
        assertEquals("One task.", a.text)
        assertEquals(listOf(ChatStep.TEXT, ChatStep.TOOL), a.steps.map { it.kind })
        assertEquals("ok", a.steps.last().status)
    }

    @Test fun stepsComeFromTheArchiveAndTheWire() {
        val m = ConversationReducer.fromArchive(HistoryMessage(id = "a1", role = "assistant", content = "x",
            steps = listOf(ChatStep(id = "loop-t", kind = ChatStep.LOOP, tool = "t", count = 3))))
        assertEquals(3, m.steps.single().count)
        val ws = WsCodec.decodeServer("""{"type":"step","turn_id":"t1","step":{"id":"s1-call_0","kind":"tool","name":"task_list","status":"ok","ms":12,"results":1,"args":""}}""")
        val step = assertIs<ServerMessage.Step>(ws).step
        assertEquals(1, step.results)
        assertEquals(12.0, step.ms)
    }

    /** SPEC §123: «Sta ragionando…» only when reasoning is really on. */
    @Test fun waitingLineSaysWhatIsGoingOn() {
        assertEquals(Waiting.WRITING, StepTimeline.waiting(emptyList(), reasoning = false), "plain turn: no reasoning label")
        assertEquals(Waiting.THINKING, StepTimeline.waiting(emptyList(), reasoning = true))
        assertEquals(Waiting.WORKING, StepTimeline.waiting(listOf(tool("a", "web_search")), reasoning = false))
        assertEquals(Waiting.WORKING, StepTimeline.waiting(listOf(tool("a", "web_search")), reasoning = true))
        val thought = ChatStep(id = "r", kind = ChatStep.REASONING, status = "running")
        assertEquals(Waiting.THINKING, StepTimeline.waiting(listOf(tool("a", "x"), thought), reasoning = false), "tokens stream")
    }
}
