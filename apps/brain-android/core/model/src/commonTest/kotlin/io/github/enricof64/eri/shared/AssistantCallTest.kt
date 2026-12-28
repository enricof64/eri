// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.shared.model.ServerMessage
import io.github.enricof64.eri.shared.model.WsCodec
import io.github.enricof64.eri.shared.push.AssistantCallPush
import io.github.enricof64.eri.shared.push.AssistantCalls
import io.github.enricof64.eri.shared.push.InMemorySeenCalls
import io.github.enricof64.eri.shared.push.PushMessage
import io.github.enricof64.eri.shared.push.UrgentCallVerdict
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue

class AssistantCallTest {
    private val id = "ac_0123456789abcdef01234567"
    private fun ring(expires: Int = 45, reason: String = "your alarm") =
        PushMessage(type = "incoming_assistant_call", title = "Vesper", body = reason, assistantCall = AssistantCallPush(id, expires, reason))

    @Test fun parsesTheServerPayload() {
        val json = """{"type":"incoming_assistant_call","title":"Vesper","body":"x","incoming_assistant_call":{"call_id":"$id","expires_s":45,"reason":"your alarm"}}"""
        val m = assertNotNull(PushMessage.parse(json))
        assertEquals(id, m.assistantCall?.callId)
        assertEquals(45, m.assistantCall?.expiresS)
        val cancel = assertNotNull(PushMessage.parse("""{"type":"incoming_assistant_call","title":"-","incoming_assistant_call":{"call_id":"$id","cancel":true}}"""))
        assertTrue(cancel.assistantCall!!.cancel)
    }

    @Test fun aBadIdOrReasonIsCleanedOrDropped() {
        val bad = PushMessage.parse("""{"type":"incoming_assistant_call","title":"V","incoming_assistant_call":{"call_id":"uc_zzz","expires_s":45}}""")
        assertNull(bad?.assistantCall)
        val long = PushMessage.parse("""{"type":"incoming_assistant_call","title":"V","incoming_assistant_call":{"call_id":"$id","expires_s":999,"reason":"${"a".repeat(200)}"}}""")!!
        assertEquals(80, long.assistantCall!!.reason.length)
        assertEquals(AssistantCalls.MAX_EXPIRES_S, long.assistantCall!!.expiresS)
    }

    @Test fun ringsOnlyWhenEncryptedAndSwitchedOnAndFresh() {
        val seen = InMemorySeenCalls()
        assertEquals(UrgentCallVerdict.NOT_ENCRYPTED, AssistantCalls.evaluate(ring(), false, true, 1_000, seen))
        assertEquals(UrgentCallVerdict.SWITCH_OFF, AssistantCalls.evaluate(ring(), true, false, 1_000, seen))
        assertEquals(UrgentCallVerdict.EXPIRED, AssistantCalls.evaluate(ring(expires = 1), true, true, 1_000, seen))
        assertEquals(UrgentCallVerdict.RING, AssistantCalls.evaluate(ring(), true, true, 1_000, seen))
        assertEquals(UrgentCallVerdict.REPLAY, AssistantCalls.evaluate(ring(), true, true, 2_000, seen))
    }

    @Test fun aCancelNeedsOnlyTheEncryptedChannel() {
        val c = PushMessage(type = "incoming_assistant_call", title = "-", assistantCall = AssistantCallPush(id, cancel = true))
        assertEquals(UrgentCallVerdict.CANCEL, AssistantCalls.evaluate(c, true, false, 0, InMemorySeenCalls()))
        assertEquals(UrgentCallVerdict.NOT_ENCRYPTED, AssistantCalls.evaluate(c, false, true, 0, InMemorySeenCalls()))
    }

    @Test fun otherTypesAreMalformedHere() {
        assertEquals(UrgentCallVerdict.MALFORMED, AssistantCalls.evaluate(PushMessage(type = "system", title = "x"), true, true, 0, InMemorySeenCalls()))
    }

    @Test fun expiryCountsFromReceipt() {
        assertEquals(1_000L + 45_000L, AssistantCalls.expiresAtMs(AssistantCallPush(id, 45), 1_000L))
        assertTrue(AssistantCalls.validId(id)); assertFalse(AssistantCalls.validId("uc_0123456789abcdef01234567"))
    }

    // ── SPEC 1004: ready.audio and audio_start ───────────────────────────────
    @Test fun readyAudioLowIsRecognisedOnlyWhenBothLegsAreOpus() {
        val low = WsCodec.decodeServer(
            """{"type":"ready","session_id":"s","features":["low_data"],"audio":{"profile":"low","up":{"codec":"opus","rate":16000,"channels":1,"bitrate":16000,"frame_ms":60,"dtx":true},"down":{"codec":"opus","rate":24000,"channels":1,"bitrate":16000,"frame_ms":40},"available":["standard","low"]}}""",
        ) as ServerMessage.Ready
        assertTrue(low.audio!!.lowDataUsable)
        assertTrue("low_data" in low.features)
        val std = WsCodec.decodeServer("""{"type":"ready","session_id":"s","audio":{"profile":"standard","up":{"codec":"pcm16","rate":16000},"down":{"codec":"pcm16","rate":24000}}}""") as ServerMessage.Ready
        assertFalse(std.audio!!.lowDataUsable)
        assertNull((WsCodec.decodeServer("""{"type":"ready","session_id":"s"}""") as ServerMessage.Ready).audio)
    }

    @Test fun audioStartCarriesTheCodec() {
        val a = WsCodec.decodeServer("""{"type":"audio_start","turn_id":"t","sample_rate":24000,"codec":"opus","bitrate":16000,"frame_ms":40}""") as ServerMessage.AudioStart
        assertEquals("opus", a.codec); assertEquals(40, a.frameMs)
        assertNull((WsCodec.decodeServer("""{"type":"audio_start","turn_id":"t"}""") as ServerMessage.AudioStart).codec)
    }

    @Test fun helloCarriesProfileAndCallIdOnlyWhenSet() {
        val plain = WsCodec.encode(io.github.enricof64.eri.shared.model.ClientMessage.Hello(deviceId = "d", appVersion = "1"))
        assertFalse("profile" in plain); assertFalse("call_id" in plain)
        val low = WsCodec.encode(io.github.enricof64.eri.shared.model.ClientMessage.Hello(deviceId = "d", appVersion = "1", profile = "low", callId = id))
        assertTrue("\"profile\":\"low\"" in low); assertTrue("\"call_id\":\"$id\"" in low)
        assertTrue("\"audio_format\":\"pcm16_16k\"" in low)
    }

    @Test fun theTwoSettingsRoundTrip() {
        val v = BrainJson.decodeFromString(io.github.enricof64.eri.shared.appsettings.AppSettingsValues.serializer(), """{"assistant_calls_enabled":true,"assistant_contact_enabled":false}""")
        assertEquals(true, v.assistantCallsEnabled); assertEquals(false, v.assistantContactEnabled)
        assertTrue(io.github.enricof64.eri.shared.appsettings.AppSettingsFields.ASSISTANT_CALLS_ENABLED in io.github.enricof64.eri.shared.appsettings.AppSettingsFields.ALL)
    }
}
