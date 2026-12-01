// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.history.CliBlock
import io.github.enricof64.eri.shared.history.CodeCli
import io.github.enricof64.eri.shared.history.CodeCliEvent
import io.github.enricof64.eri.shared.history.CodeCliEvents
import io.github.enricof64.eri.shared.history.CodeSession
import io.github.enricof64.eri.shared.history.CodeSessionList
import io.github.enricof64.eri.shared.model.BrainJson
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/** SPEC §495: the `eri` CLI's mirrored sessions on the phone. */
class CodeCliTest {
    @Test
    fun aCliRowParsesAsReadOnlyWithItsMachine() {
        val l = BrainJson.decodeFromString(CodeSessionList.serializer(), """{"results":[
            {"id":"cli-ab12","origin":"cli","read_only":true,"status":"mirrored","title":"fix","path":"~/proj","project":"p","machine":"mac","created":1.0,"updated":5.5,"events":3,"last_seq":2,"future":"x"},
            {"id":"c1","status":"idle","updated":9}]}""")
        val cli = l.results[0]
        assertTrue(cli.isCli && cli.readOnly)
        assertEquals("mac", CodeCli.machineOf(cli))
        assertEquals("mirrored", cli.status)
        val plain = l.results[1]
        assertFalse(plain.isCli || plain.readOnly)
        assertEquals(null, CodeCli.machineOf(plain))
    }

    @Test
    fun anOlderServerRowWithoutTheFieldsStaysACodeSession() {
        val s = BrainJson.decodeFromString(CodeSession.serializer(), """{"id":"abc","status":"running","updated":1}""")
        assertEquals("", s.origin)
        assertFalse(s.isCli)
        // the id prefix alone marks a mirrored one too (a row cached before `origin` was read)
        assertTrue(CodeSession(id = "cli-1").isCli)
    }

    @Test
    fun eventsParseAndUnknownKindsAndNullsDoNotBreak() {
        val e = BrainJson.decodeFromString(CodeCliEvents.serializer(), """{"results":[
            {"id":"a","seq":1,"ts":1.5,"kind":"message","body":{"role":"user","text":"hi"}},
            {"id":"b","seq":2,"kind":"tool_call","body":{"tool":"bash","args":{"command":"ls"}}},
            {"id":"c","seq":3,"kind":"tool_result","body":{"tool":"bash","ok":false,"text":"boom"}},
            {"id":"d","seq":4,"kind":"model","body":{"model":"qwen"}},
            {"id":"e","seq":5,"kind":"thinking_v2","body":{"x":1}},
            {"id":"f","seq":6,"kind":"message","body":null}]}""").results
        val b = CodeCli.blocks(e)
        assertEquals(CliBlock.Message(1, true, "hi"), b[0])
        assertEquals("bash", (b[1] as CliBlock.ToolCall).tool)
        assertTrue((b[1] as CliBlock.ToolCall).args.contains("ls"))
        assertFalse((b[2] as CliBlock.ToolResult).ok)
        assertEquals(CliBlock.Model(4, "qwen"), b[3])
        assertEquals(CliBlock.Other(5, "thinking_v2"), b[4])
        assertEquals(CliBlock.Message(6, false, ""), b[5])
    }

    private fun ev(seq: Int, text: String = "t$seq") = CodeCliEvent(id = "e$seq", seq = seq, kind = "message",
        body = buildJsonObject { put("role", "assistant"); put("text", text) })

    @Test
    fun mergeOrdersBySeqAndDropsRepeats() {
        val m = CodeCli.merge(listOf(ev(3), ev(1)), listOf(ev(2), ev(3, "again")))
        assertEquals(listOf(1, 2, 3), m.map { it.seq })
        assertEquals("again", (CodeCli.block(m[2]) as CliBlock.Message).text)
        assertEquals(3, CodeCli.cursor(m))
        assertEquals(-1, CodeCli.cursor(emptyList()))
    }

    @Test
    fun aFullPageMeansThereMayBeMore() {
        assertTrue(CodeCli.hasMore(List(CodeCli.PAGE_LIMIT) { ev(it) }))
        assertFalse(CodeCli.hasMore(List(CodeCli.PAGE_LIMIT - 1) { ev(it) }))
    }

    @Test
    fun longToolTextIsCut() {
        val big = "x".repeat(CodeCli.MAX_TEXT + 500)
        val r = CodeCli.block(CodeCliEvent(seq = 1, kind = "tool_result", body = buildJsonObject { put("tool", "t"); put("text", big) })) as CliBlock.ToolResult
        assertEquals(CodeCli.MAX_TEXT, r.text.length)
        assertTrue(r.ok)
    }
}
