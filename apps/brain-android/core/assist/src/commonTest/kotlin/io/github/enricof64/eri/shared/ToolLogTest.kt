// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.assist.ToolLog
import io.github.enricof64.eri.shared.device.DeviceAgent
import io.github.enricof64.eri.shared.device.DeviceTool
import io.github.enricof64.eri.shared.device.DeviceToolResult
import io.github.enricof64.eri.shared.model.AssistResponse
import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.shared.model.DeviceAction
import io.github.enricof64.eri.shared.model.Risk
import io.github.enricof64.eri.shared.model.ServerMessage
import io.github.enricof64.eri.shared.model.Timings
import io.github.enricof64.eri.shared.model.WsCodec
import kotlinx.coroutines.test.runTest
import kotlinx.serialization.json.JsonObject
import kotlin.test.AfterTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** `timings.tools` esteso (tool, source, results, err) e righe del log `BrainTools`. */
class ToolLogTest {

    private val lines = mutableListOf<String>()

    @AfterTest fun reset() {
        ToolLog.sink = {}
    }

    @Test fun parsesNewToolFields() {
        val r = BrainJson.decodeFromString(
            AssistResponse.serializer(),
            """{"session_id":"s","text":"ok","device_actions":[],"timings":{"total":900,"tools":[
              {"tool":"ask_brain","name":"ask_brain","source":"mem0+rag","results":7,"ms":412,"ok":true},
              {"tool":"home_control","name":"home_control","source":"home-assistant:light","results":null,"ms":80,"ok":false,"err":"http_500"},
              {"tool":"set_timer","name":"set_timer","source":"device:set_timer","results":null,"ms":35,"ok":true,"device":true},
              {"tool":"weather","name":"weather","source":"open-meteo","results":3,"ms":120,"ok":true,"prefetch":true,"futuro":1}
            ]}}""",
        )
        val tools = r.timings!!.tools
        assertEquals(4, tools.size)
        assertEquals("ask_brain", tools[0].label)
        assertEquals("mem0+rag", tools[0].source)
        assertEquals(7, tools[0].results)
        assertNull(tools[1].results)
        assertEquals("http_500", tools[1].err)
        assertEquals(true, tools[2].device)
        assertEquals(true, tools[3].prefetch)
    }

    @Test fun oldServerFormatStillParses() {
        val m = WsCodec.decodeServer(
            """{"type":"done","turn_id":"t1","expect_followup":false,"timings":{"tools":[{"name":"web_search","ms":300}]}}""",
        )
        val t = (m as ServerMessage.Done).timings!!.tools.single()
        assertEquals("web_search", t.label)
        assertNull(t.source)
        assertNull(t.results)
        assertEquals("tool=web_search source=? results=null ms=300 ok=?", ToolLog.line(t))
    }

    @Test fun serverLinesSkipDeviceEntriesAndUseLastTimings() {
        ToolLog.sink = { lines += it }
        val first = Timings(tools = listOf(io.github.enricof64.eri.shared.model.ToolTiming("ask_brain", 412.4, true, tool = "ask_brain", source = "mem0+rag", results = 7)))
        val last = first.copy(
            tools = first.tools + io.github.enricof64.eri.shared.model.ToolTiming("set_timer", 35.0, true, source = "device:set_timer", device = true),
        )
        assertEquals(2, ToolLog.toolsOf(listOf(first, last, Timings())).size)
        ToolLog.server(last, "voce")
        assertEquals(listOf("tool=ask_brain source=mem0+rag results=7 ms=412 ok=true via=voce"), lines)
    }

    @Test fun deviceAgentLogsEachExecution() = runTest {
        ToolLog.sink = { lines += it }
        val failing = object : DeviceTool {
            override val name = "open_app"
            override val description = "apre un'app"
            override val parameters = JsonObject(emptyMap())
            override val risk = Risk.LOW
            override suspend fun execute(args: JsonObject) = DeviceToolResult.fail("not_found: nessuna app «Pippo»")
        }
        val agent = DeviceAgent(listOf(failing))
        agent.execute(DeviceAction(id = "a1", name = "open_app"))
        agent.execute(DeviceAction(id = "a2", name = "open_app"), source = "local:L0")
        assertTrue(lines[0].startsWith("tool=open_app source=device:open_app results=null ms="), lines[0])
        assertTrue(lines[0].endsWith("ok=false err=not_found"), lines[0])
        assertTrue(lines[1].contains("source=local:L0"), lines[1])
    }
}
