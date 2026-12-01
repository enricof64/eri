// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.assist.AssistTextSession
import io.github.enricof64.eri.shared.device.ConfirmationPrompt
import io.github.enricof64.eri.shared.device.DeviceAgent
import io.github.enricof64.eri.shared.device.DeviceTool
import io.github.enricof64.eri.shared.device.DeviceToolResult
import io.github.enricof64.eri.shared.device.int
import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.shared.model.DeviceAction
import io.github.enricof64.eri.shared.model.Risk
import io.github.enricof64.eri.shared.net.BrainApi
import io.github.enricof64.eri.shared.net.brainHttpClient
import io.ktor.client.engine.mock.MockEngine
import io.ktor.client.engine.mock.respond
import io.ktor.client.engine.mock.toByteArray
import io.ktor.http.HttpHeaders
import io.ktor.http.headersOf
import kotlinx.coroutines.test.runTest
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

private class FakeTimer : DeviceTool {
    var lastSeconds: Int? = null
    override val name = "set_timer"
    override val description = "timer"
    override val parameters = buildJsonObject { put("type", "object") }
    override val risk = Risk.LOW
    override suspend fun execute(args: JsonObject): DeviceToolResult {
        lastSeconds = args.int("seconds"); return DeviceToolResult.ok("timer di ${lastSeconds}s")
    }
}

private class FakeSms : DeviceTool {
    var sent = false
    override val name = "send_sms"
    override val description = "sms"
    override val parameters = buildJsonObject { put("type", "object") }
    override val risk = Risk.HIGH
    override suspend fun execute(args: JsonObject): DeviceToolResult { sent = true; return DeviceToolResult.ok("inviato") }
}

class AssistSessionTest {
    private val json = headersOf(HttpHeaders.ContentType, "application/json")

    @Test fun sessionIdIsKeptAcrossTurns() = runTest {
        val bodies = mutableListOf<JsonObject>()
        val engine = MockEngine { req ->
            bodies += BrainJson.parseToJsonElement(req.body.toByteArray().decodeToString()).jsonObject
            respond("""{"session_id":"s1","text":"ok","device_actions":[]}""", headers = json)
        }
        val s = AssistTextSession(BrainApi("https://x", "t", brainHttpClient(engine)))
        s.send("primo"); s.send("secondo")
        assertFalse("session_id" in bodies[0])
        assertEquals("s1", bodies[1]["session_id"]!!.jsonPrimitive.content)
    }

    @Test fun deviceActionLoop() = runTest {
        val paths = mutableListOf<String>()
        val engine = MockEngine { req ->
            paths += req.url.encodedPath
            if (req.url.encodedPath == "/v1/assist") {
                val body = req.body.toByteArray().decodeToString()
                assertTrue("\"device_tools\"" in body && "set_timer" in body, body)
                respond("""{"session_id":"s1","text":"","device_actions":[{"id":"a1","name":"set_timer","args":{"seconds":180},"risk":"low"}],"timings":{"total":300}}""", headers = json)
            } else {
                val body = BrainJson.parseToJsonElement(req.body.toByteArray().decodeToString()).jsonObject
                assertEquals("a1", body["id"]!!.jsonPrimitive.content)
                assertEquals("true", body["ok"]!!.jsonPrimitive.content)
                respond("""{"session_id":"s1","text":"Timer di 3 minuti avviato.","device_actions":[],"timings":{"total":200}}""", headers = json)
            }
        }
        val timer = FakeTimer()
        val s = AssistTextSession(BrainApi("https://x", "t", brainHttpClient(engine)), DeviceAgent(listOf(timer)))
        val turn = s.send("timer di 3 minuti")
        assertEquals("Timer di 3 minuti avviato.", turn.text)
        assertEquals(180, timer.lastSeconds)
        assertEquals(listOf("/v1/assist", "/v1/assist/action_result"), paths)
        assertEquals(2, turn.serverTimings.size)
        assertTrue(turn.actions.single().ok)
    }

    @Test fun highRiskNeedsConfirmation() = runTest {
        val sms = FakeSms()
        val agent = DeviceAgent(listOf(sms))
        val action = DeviceAction("a", null, "send_sms", JsonObject(emptyMap()), Risk.HIGH, "Mando?")
        assertTrue(agent.needsConfirmation(action))
        val refused = agent.execute(action, ConfirmationPrompt { false })
        assertFalse(refused.ok); assertFalse(sms.sent)
        val noPrompt = agent.execute(action, null)
        assertFalse(noPrompt.ok); assertFalse(sms.sent)
        assertTrue(agent.execute(action, ConfirmationPrompt { true }).ok); assertTrue(sms.sent)
    }

    @Test fun localRiskWinsOverServerRisk() {
        val agent = DeviceAgent(listOf(FakeSms()))
        // Il server dice "low" ma lo strumento è "high": si chiede conferma comunque.
        assertTrue(agent.needsConfirmation(DeviceAction("a", null, "send_sms", risk = Risk.LOW)))
        assertFalse(DeviceAgent(listOf(FakeTimer())).needsConfirmation(DeviceAction("b", null, "set_timer")))
    }

    @Test fun unknownToolFails() = runTest {
        val r = DeviceAgent(emptyList()).execute(DeviceAction("a", null, "flashlight"))
        assertFalse(r.ok)
    }
}
