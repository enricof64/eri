// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.conversation.TimelineRow
import io.github.enricof64.eri.chat.conversation.TurnTimeline
import io.github.enricof64.eri.shared.history.ChatStep
import io.github.enricof64.eri.shared.model.BrainJson
import kotlinx.serialization.json.JsonObject
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** SPEC §312.5: the web's vectors (mem0-dashboard/tests/steps.test.mjs). Fictional data. */
class TurnTimelineTest {
    @Test
    fun interimTextInlineInOrderReasoningInOneToggleToolsBehindOneRow() {
        val steps = listOf(
            ChatStep(id = "r1", kind = ChatStep.REASONING, status = "ok", ms = 34000.0, text = "hmm"),
            ChatStep(id = "t0", kind = ChatStep.TEXT, text = "Found 14 of 15.\n1. A\n2. B", phase = "interim", seg = 0),
        ) + (0 until 16).map { ChatStep(id = "c$it", kind = ChatStep.TOOL, name = "search_book", status = "ok", ms = 100.0) } + listOf(
            ChatStep(id = "r2", kind = ChatStep.REASONING, status = "ok", ms = 6000.0),
            ChatStep(id = "t1", kind = ChatStep.TEXT, text = "Retrying the last one.", phase = "interim", seg = 1),
            ChatStep(id = "c99", kind = ChatStep.TOOL, name = "request_book", status = "running", args = "query=Harbor Lights"),
        )
        val m = TurnTimeline.of(steps, totalMs = 607000.0)
        assertEquals(listOf("Found 14 of 15.\n1. A\n2. B", "Retrying the last one."), m.texts.map { it.text })
        assertEquals(2, m.thinking!!.count)
        assertEquals(40000.0, m.thinking!!.ms)
        assertEquals(17, m.work!!.count)
        assertEquals(607000.0, m.work!!.ms)
        assertTrue(m.work!!.running)
        assertEquals("request_book", m.work!!.current!!.tool)
        assertEquals("Harbor Lights", m.work!!.current!!.detail)
        assertEquals(listOf("search_book" to 16, "request_book" to 1), m.work!!.rows.map { (it as TimelineRow.Tool).let { t -> t.name to t.count } }) // «(16)»
        assertTrue(m.progress.isEmpty())
    }

    @Test
    fun onlyTextIsNoWorkRowAProgressListStaysVisible() {
        val only = TurnTimeline.of(listOf(ChatStep(id = "t", kind = ChatStep.TEXT, text = "Hi")))
        assertNull(only.work)
        assertNull(only.thinking)
        val display = BrainJson.parseToJsonElement("""{"type":"progress_list","items":[]}""") as JsonObject
        val m = TurnTimeline.of(listOf(ChatStep(id = "c1", kind = ChatStep.TOOL, name = "x", status = "ok", display = display),
            ChatStep(id = "s", kind = ChatStep.SHARED_FILE, fileId = "a".repeat(12), name = "f.txt", session = "s1")))
        assertEquals(1, m.progress.size)
        assertEquals(1, m.work!!.count)
        assertEquals(TurnTimeline.EMPTY, TurnTimeline.of(emptyList()))
    }

    @Test
    fun hiddenReasoningLeavesNoThinkingBlock() {
        val m = TurnTimeline.of(listOf(ChatStep(id = "r", kind = ChatStep.REASONING, text = "x", ms = 1000.0)), showThinking = false)
        assertNull(m.thinking)
    }

    @Test
    fun aToolStepReplacedByIdKeepsItsDisplayAndInterimTextKeepsItsLines() {
        val display = BrainJson.parseToJsonElement("""{"type":"progress_list","items":[]}""") as JsonObject
        val running = ChatStep(id = "c1", kind = ChatStep.TOOL, name = "x", status = "running", display = display)
        val done = running.copy(status = "ok")
        val list = io.github.enricof64.eri.chat.conversation.StepTimeline.apply(listOf(running), done)
        assertEquals(1, list.size)
        assertTrue(list[0].display != null)
        val t = io.github.enricof64.eri.chat.conversation.StepTimeline.apply(emptyList(), ChatStep(id = "t", kind = ChatStep.TEXT, text = "a\nb", phase = "interim", seg = 0))
        assertEquals("a\nb", t[0].text)
    }
}
