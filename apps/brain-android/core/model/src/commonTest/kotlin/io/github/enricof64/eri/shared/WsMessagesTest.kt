// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.model.AssistMode
import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.model.DeviceToolSpec
import io.github.enricof64.eri.shared.model.GeoPoint
import io.github.enricof64.eri.shared.model.Risk
import io.github.enricof64.eri.shared.model.ServerMessage
import io.github.enricof64.eri.shared.model.WsCodec
import io.github.enricof64.eri.shared.model.WsProtocol
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertIs
import kotlin.test.assertNull
import kotlin.test.assertTrue

/**
 * Ogni messaggio del WebSocket di SPEC §1.3, nei due versi.
 * I nomi dei campi sono quelli del contratto, scritti a mano qui: se qualcuno
 * cambia un @SerialName, il test lo dice.
 */
class WsMessagesTest {

    private fun enc(m: ClientMessage): JsonObject = BrainJson.parseToJsonElement(WsCodec.encode(m)).jsonObject
    private fun JsonObject.str(k: String) = this[k]?.jsonPrimitive?.content

    // ── client → server ─────────────────────────────────────────────────────

    @Test fun hello() {
        val o = enc(
            ClientMessage.Hello(
                deviceId = "pixel", appVersion = "0.1.0", mode = AssistMode.OVERLAY,
                deviceTools = listOf(DeviceToolSpec("set_timer", "timer", buildJsonObject { put("type", "object") }, Risk.LOW)),
            ),
        )
        assertEquals("hello", o.str("type"))
        assertEquals("pixel", o.str("device_id"))
        assertEquals("0.1.0", o.str("app_version"))
        assertEquals("it", o.str("lang"))
        assertEquals("overlay", o.str("mode"))
        assertEquals("true", o.str("tts"))
        assertEquals("pcm16_16k", o.str("audio_format"))
        val tool = (o["device_tools"] as kotlinx.serialization.json.JsonArray)[0].jsonObject
        assertEquals("set_timer", tool.str("name"))
        assertEquals("low", tool.str("risk"))
        assertEquals("object", tool["parameters"]!!.jsonObject.str("type"))
        assertFalse("token" in o, "token assente non deve viaggiare come null")
    }

    @Test fun helloModes() {
        for ((mode, wire) in listOf(AssistMode.APP to "app", AssistMode.CAR to "car", AssistMode.COVER to "cover")) {
            assertEquals(wire, enc(ClientMessage.Hello("d", "v", mode = mode)).str("mode"))
        }
    }

    @Test fun context() {
        val o = enc(
            ClientMessage.Context(
                foregroundApp = "com.whatsapp", screenText = "ciao", location = GeoPoint(45.0, 7.6),
                battery = 80, localTime = "2026-10-06T18:00:00+02:00", timezone = "Europe/Rome",
            ),
        )
        assertEquals("context", o.str("type"))
        assertEquals("com.whatsapp", o.str("foreground_app"))
        assertEquals("ciao", o.str("screen_text"))
        assertEquals("45.0", o["location"]!!.jsonObject.str("lat"))
        assertEquals("80", o.str("battery"))
        assertEquals("2026-10-06T18:00:00+02:00", o.str("local_time"))
        assertEquals("Europe/Rome", o.str("timezone"))
    }

    @Test fun audioStartEnd() {
        assertEquals(mapOf("type" to "audio_start", "turn_id" to "t1"), enc(ClientMessage.AudioStart("t1")).mapValues { it.value.jsonPrimitive.content })
        assertEquals(mapOf("type" to "audio_end", "turn_id" to "t1"), enc(ClientMessage.AudioEnd("t1")).mapValues { it.value.jsonPrimitive.content })
    }

    @Test fun text() {
        val o = enc(ClientMessage.Text("t2", "che tempo fa?"))
        assertEquals("text", o.str("type")); assertEquals("t2", o.str("turn_id")); assertEquals("che tempo fa?", o.str("text"))
    }

    @Test fun textWithThinkingAndReasoningLevel() {
        val o = enc(ClientMessage.Text("t2", "ciao", thinking = true, reasoningLevel = "low"))
        assertEquals("text", o.str("type"))
        assertEquals("true", o.str("thinking"))
        assertEquals("low", o.str("reasoning_level"))
        val plain = enc(ClientMessage.Text("t3", "hello"))
        assertFalse("thinking" in plain, "null thinking should not be encoded")
        assertFalse("reasoning_level" in plain, "null reasoning_level should not be encoded")
    }

    @Test fun screenshot() {
        val o = enc(ClientMessage.Screenshot("t3", dataB64 = "AAA="))
        assertEquals("screenshot", o.str("type")); assertEquals("image/jpeg", o.str("mime")); assertEquals("AAA=", o.str("data_b64"))
        assertEquals("t3", o.str("turn_id"))
    }

    @Test fun actionResult() {
        val ok = enc(ClientMessage.ActionResult("a1", true, JsonPrimitive("timer avviato")))
        assertEquals("action_result", ok.str("type")); assertEquals("a1", ok.str("id")); assertEquals("true", ok.str("ok"))
        assertEquals("timer avviato", ok.str("result")); assertFalse("error" in ok)
        val ko = enc(ClientMessage.ActionResult("a2", false, error = "negato"))
        assertEquals("false", ko.str("ok")); assertEquals("negato", ko.str("error")); assertFalse("result" in ko)
    }

    @Test fun cancelAndPing() {
        val c = enc(ClientMessage.Cancel("t4"))
        assertEquals("cancel", c.str("type")); assertEquals("t4", c.str("turn_id"))
        assertEquals(mapOf("type" to "ping"), enc(ClientMessage.Ping).mapValues { it.value.jsonPrimitive.content })
    }

    @Test fun clientRoundTrip() {
        val all = listOf(
            ClientMessage.Hello("d", "v"), ClientMessage.Context(battery = 5), ClientMessage.AudioStart("t"),
            ClientMessage.AudioEnd("t"), ClientMessage.Text("t", "x"), ClientMessage.Screenshot("t", dataB64 = "x"),
            ClientMessage.ActionResult("a", true), ClientMessage.Cancel("t"), ClientMessage.Ping,
        )
        for (m in all) assertEquals(m, WsCodec.decodeClient(WsCodec.encode(m)))
    }

    // ── server → client ─────────────────────────────────────────────────────

    @Test fun ready() {
        val m = WsCodec.decodeServer("""{"type":"ready","session_id":"s1","profile":{"user_id":"alice","display_name":"Alice"},"server_version":"0.1"}""")
        assertIs<ServerMessage.Ready>(m)
        assertEquals("s1", m.sessionId); assertEquals("alice", m.profile!!.userId); assertEquals("Alice", m.profile.displayName)
        assertEquals("0.1", m.serverVersion)
    }

    @Test fun transcript() {
        val m = WsCodec.decodeServer("""{"type":"transcript","turn_id":"t1","text":"ciao","final":true}""")
        assertIs<ServerMessage.Transcript>(m); assertTrue(m.final); assertEquals("ciao", m.text)
    }

    @Test fun status() {
        val m = WsCodec.decodeServer("""{"type":"status","turn_id":"t1","text":"Cerco sul web…"}""")
        assertIs<ServerMessage.Status>(m); assertEquals("Cerco sul web…", m.text)
    }

    @Test fun textDeltaAndDone() {
        val d = WsCodec.decodeServer("""{"type":"text_delta","turn_id":"t1","delta":"Ci"}""")
        assertIs<ServerMessage.TextDelta>(d); assertEquals("Ci", d.delta)
        val t = WsCodec.decodeServer("""{"type":"text_done","turn_id":"t1","text":"Ciao"}""")
        assertIs<ServerMessage.TextDone>(t); assertEquals("Ciao", t.text)
    }

    @Test fun audioStartEndServer() {
        val s = WsCodec.decodeServer("""{"type":"audio_start","turn_id":"t1","sample_rate":24000}""")
        assertIs<ServerMessage.AudioStart>(s); assertEquals(24000, s.sampleRate)
        assertIs<ServerMessage.AudioEnd>(WsCodec.decodeServer("""{"type":"audio_end","turn_id":"t1"}"""))
    }

    @Test fun deviceAction() {
        val m = WsCodec.decodeServer(
            """{"type":"device_action","id":"a1","turn_id":"t1","name":"send_sms","args":{"to":"Bob","text":"arrivo"},"risk":"high","confirm_text":"Mando a Bob: arrivo?"}""",
        )
        assertIs<ServerMessage.DeviceActionRequest>(m)
        assertEquals("send_sms", m.name); assertEquals(Risk.HIGH, m.risk)
        assertEquals("Bob", m.args["to"]!!.jsonPrimitive.content)
        assertEquals("Mando a Bob: arrivo?", m.confirmText)
        assertEquals("a1", m.toDeviceAction().id)
    }

    @Test fun done() {
        val m = WsCodec.decodeServer(
            """{"type":"done","turn_id":"t1","expect_followup":true,"timings":{"stt":410,"llm_first_token":620.5,"llm_total":900,"tools":[{"name":"ask_brain","ms":120}],"tts_first_audio":1100,"total":1500}}""",
        )
        assertIs<ServerMessage.Done>(m)
        assertTrue(m.expectFollowup)
        val t = m.timings!!
        assertEquals(410.0, t.stt); assertEquals(620.5, t.llmFirstToken); assertEquals(900.0, t.llmTotal)
        assertEquals("ask_brain", t.tools.single().name); assertEquals(120.0, t.tools.single().ms)
        assertEquals(1100.0, t.ttsFirstAudio); assertEquals(1500.0, t.total)
    }

    @Test fun error() {
        val m = WsCodec.decodeServer("""{"type":"error","code":"llm_timeout","message":"il modello non risponde"}""")
        assertIs<ServerMessage.Error>(m); assertNull(m.turnId); assertEquals("llm_timeout", m.code)
    }

    @Test fun pong() {
        assertEquals(ServerMessage.Pong, WsCodec.decodeServer("""{"type":"pong"}"""))
    }

    @Test fun reattachMessages() {
        assertEquals("""{"type":"attach","conversation_id":"c1"}""", WsCodec.encode(ClientMessage.Attach("c1")))
        val st = WsCodec.decodeServer(
            """{"type":"turn_state","conversation_id":"c1","status":"streaming","turn_id":"t1","text":"Hi","status_text":"","user_text":"q","started_at":1.5,"awaiting_device":false}""",
        )
        assertIs<ServerMessage.TurnState>(st)
        assertTrue(st.toStatus().streaming)
        assertEquals("Hi", st.text)
        val started = WsCodec.decodeServer("""{"type":"turn_started","turn_id":"t1","conversation_id":"c1"}""")
        assertEquals(ServerMessage.TurnStarted("t1", "c1"), started)
        val none = WsCodec.decodeServer("""{"type":"turn_state","conversation_id":"c1","status":"none"}""")
        assertIs<ServerMessage.TurnState>(none)
        assertFalse(none.toStatus().streaming)
    }

    @Test fun unknownTypeDoesNotCrash() {
        val m = WsCodec.decodeServer("""{"type":"emotion","value":"happy"}""")
        assertIs<ServerMessage.Unknown>(m); assertEquals("emotion", m.originalType)
        assertIs<ServerMessage.Unknown>(WsCodec.decodeServer("non json"))
    }

    @Test fun extraFieldsAreIgnored() {
        val m = WsCodec.decodeServer("""{"type":"pong","ts":123}""")
        assertEquals(ServerMessage.Pong, m)
    }

    @Test fun serverRoundTrip() {
        val all = listOf(
            ServerMessage.Ready("s"), ServerMessage.Transcript("t", "x", true), ServerMessage.Status("t", "x"),
            ServerMessage.TextDelta("t", "x"), ServerMessage.TextDone("t", "x"), ServerMessage.AudioStart("t", 24000),
            ServerMessage.AudioEnd("t"), ServerMessage.DeviceActionRequest("a", "t", "set_timer"),
            ServerMessage.Done("t"), ServerMessage.Error("t", "c", "m"), ServerMessage.Pong,
        )
        for (m in all) assertEquals(m, WsCodec.decodeServer(WsCodec.encodeServer(m)))
    }

    // ── SPEC §161: real-time voice ──────────────────────────────────────────

    @Test fun realtimeVoiceMessages() {
        assertEquals("""{"type":"audio_pause","turn_id":"t1"}""", WsCodec.encode(ClientMessage.AudioPause("t1")))
        assertEquals("""{"type":"audio_resume","turn_id":"t1"}""", WsCodec.encode(ClientMessage.AudioResume("t1")))
        val played = enc(ClientMessage.Played("t1", 1250))
        assertEquals("played", played.str("type"))
        assertEquals("1250", played.str("played_ms"))
        val hint = assertIs<ServerMessage.Endpoint>(
            WsCodec.decodeServer("""{"type":"endpoint","turn_id":"t1","complete":true,"stt_ms":212}"""))
        assertEquals(ServerMessage.Endpoint("t1", complete = true, sttMs = 212), hint)
        val ready = assertIs<ServerMessage.Ready>(
            WsCodec.decodeServer("""{"type":"ready","session_id":"s","features":["audio_pause","played"]}"""))
        assertEquals(listOf("audio_pause", "played"), ready.features)
        // an older server: no features at all
        assertTrue(assertIs<ServerMessage.Ready>(WsCodec.decodeServer("""{"type":"ready","session_id":"s"}""")).features.isEmpty())
    }

    // ── SPEC §224 / §217: voice instrumentation and restart ─────────────────

    @Test fun firstAudioMessage() {
        val o = enc(ClientMessage.FirstAudio("t1", 1750))
        assertEquals("first_audio", o.str("type"))
        assertEquals("t1", o.str("turn_id"))
        assertEquals("1750", o.str("speech_end_to_first_sample_ms"))
        assertEquals(ClientMessage.FirstAudio("t1", 1750), WsCodec.decodeClient(WsCodec.encode(ClientMessage.FirstAudio("t1", 1750))))
    }

    @Test fun ackHintDecodes() {
        val m = WsCodec.decodeServer("""{"type":"ack_hint","turn_id":"t1","after_ms":1200,"tool":"web_search"}""")
        assertEquals(ServerMessage.AckHint("t1", 1200, "web_search"), m)
        // tolerant of a missing tool or of fields a newer server adds
        assertEquals(ServerMessage.AckHint("t1", 800, null), WsCodec.decodeServer("""{"type":"ack_hint","turn_id":"t1","after_ms":800,"x":1}"""))
    }

    /** SPEC §843.2: the server adds `v` and `seq` to every turn event; old and new apps must read it as before. */
    @Test fun additiveVersionAndSeqAreIgnored() {
        val m = WsCodec.decodeServer("""{"type":"text_delta","turn_id":"t1","delta":"Ciao","v":1,"seq":7}""")
        val d = assertIs<ServerMessage.TextDelta>(m)
        assertEquals("t1", d.turnId)
        assertEquals("Ciao", d.delta)
    }

    @Test fun newerServerTypesStayUnknown() {
        // a type this app does not know, with the fields of the family: ignored, never a crash
        for (raw in listOf(
            """{"type":"ack_hint_v2","turn_id":"t1","after_ms":10}""",
            """{"type":"server_hint","what":"restart_soon"}""",
            """{"type":"first_audio_ack","turn_id":"t1"}""",
        )) assertIs<ServerMessage.Unknown>(WsCodec.decodeServer(raw))
        val unk = assertIs<ServerMessage.Unknown>(WsCodec.decodeServer("""{"type":"server_hint","what":"restart_soon"}"""))
        assertEquals("server_hint", unk.originalType)
    }

    @Test fun restartCodes() {
        assertTrue(WsProtocol.isRestart("server.restarting"))
        assertTrue(WsProtocol.isRestart("interrupted"))
        assertFalse(WsProtocol.isRestart("internal"))
        assertFalse(WsProtocol.isRestart(null))
        assertEquals(1012.toShort(), WsProtocol.CLOSE_SERVICE_RESTART)
        assertEquals("server.restarting", WsProtocol.restartingMessage().code)
    }
}
