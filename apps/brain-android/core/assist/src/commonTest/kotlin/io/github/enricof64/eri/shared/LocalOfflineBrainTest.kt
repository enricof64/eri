// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.assist.local.LocalOfflineBrain
import io.github.enricof64.eri.shared.assist.local.OfflineQueue
import io.github.enricof64.eri.shared.assist.local.Tier
import io.github.enricof64.eri.shared.assist.voice.offline.ActionOutcome
import io.github.enricof64.eri.shared.assist.voice.offline.OfflineReplySink
import io.github.enricof64.eri.shared.assist.voice.offline.OfflineTurn
import io.github.enricof64.eri.shared.assist.voice.offline.RouteReason
import io.github.enricof64.eri.shared.assist.voice.offline.VoiceLang
import io.github.enricof64.eri.shared.device.DeviceAgent
import io.github.enricof64.eri.shared.device.DeviceTool
import io.github.enricof64.eri.shared.device.DeviceToolResult
import io.github.enricof64.eri.shared.model.Risk
import io.github.enricof64.eri.shared.model.Timings
import kotlinx.coroutines.test.runTest
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

/** P4a ↔ P4b: sul trasporto locale di P4b rispondono regole/modello/coda di P4a. */
class LocalOfflineBrainTest {
    private class NeverRun(override val name: String) : DeviceTool {
        var runs = 0
        override val description = name
        override val risk = Risk.LOW
        override val parameters = buildJsonObject { put("type", "object") }
        override suspend fun execute(args: JsonObject): DeviceToolResult { runs++; return DeviceToolResult.ok("diretto") }
    }

    private class Sink : OfflineReplySink {
        val said = StringBuilder()
        val actions = mutableListOf<Pair<String, JsonObject>>()
        var engine: String? = null
        override suspend fun delta(text: String) { said.append(text) }
        override suspend fun status(text: String) {}
        override suspend fun deviceAction(name: String, args: JsonObject, risk: Risk, confirmText: String?): ActionOutcome {
            actions += name to args
            return ActionOutcome(true, JsonPrimitive("ok"))
        }
        override fun expectFollowup(value: Boolean) {}
        override fun engine(name: String) { engine = name }
    }

    private fun turn(text: String) = OfflineTurn("t1", text, VoiceLang.IT, RouteReason.entries.first())

    @Test fun rulesGoThroughTheSessionNotDirectly() = runTest {
        val timer = NeverRun("set_timer")
        val brain = LocalOfflineBrain(agent = { DeviceAgent(listOf(timer)) }, model = null)
        val sink = Sink()
        brain.reply(turn("timer di 3 minuti"), sink)
        assertEquals(0, timer.runs) // l'azione la esegue la sessione (conferme, permessi)
        assertEquals("set_timer", sink.actions.single().first)
        assertEquals("Timer di 3 minuti avviato", sink.said.toString())
        assertEquals(LocalOfflineBrain.ENGINE_RULES, sink.engine)
        assertEquals(Tier.RULES, Tier.ofServer(Timings(model = sink.engine)))
    }

    @Test fun withoutModelItQueuesAndSaysSo() = runTest {
        val queue = OfflineQueue(MemoryKv())
        val brain = LocalOfflineBrain(agent = { DeviceAgent(emptyList()) }, model = null, queue = queue)
        val sink = Sink()
        brain.reply(turn("cosa ho fatto ieri?"), sink)
        assertTrue(sink.said.startsWith("Sono offline"))
        assertEquals(1, queue.all().size)
        assertEquals(Tier.LOCAL_MODEL, Tier.ofServer(Timings(model = sink.engine)))
    }
}
