// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.history.CodeRemote
import io.github.enricof64.eri.shared.history.RemoteConfig
import io.github.enricof64.eri.shared.history.RemoteFrame
import io.github.enricof64.eri.shared.history.RemoteMachine
import io.github.enricof64.eri.shared.history.RemoteRequest
import io.github.enricof64.eri.shared.history.RemoteView
import io.github.enricof64.eri.shared.model.BrainJson
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.jsonObject
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** SPEC §771: driving a QuERI session from the phone. Fictional data only. */
class CodeRemoteTest {
    private val sid = "cli-aaaaaaaaaaaaaaaaaaaaaaaa"
    private fun machine(o: RemoteMachine.() -> RemoteMachine = { this }) =
        RemoteMachine(id = "m_" + "a".repeat(20), name = "mac", armed = true, online = true, session = sid, state = "idle", mode = "plan", readOnly = false).o()

    @Test fun nothingToShowUnlessTheServerOffersIt() {
        assertEquals(RemoteView.OFF, CodeRemote.view(null, listOf(machine()), sid).first)
        assertEquals(RemoteView.OFF, CodeRemote.view(RemoteConfig(enabled = false), listOf(machine()), sid).first)
        assertEquals(RemoteView.OFF, CodeRemote.view(RemoteConfig(enabled = true, canDrive = true), emptyList(), sid).first)
    }

    @Test fun theViewFollowsTheMachineAndWhatThisClientMayDo() {
        val conf = RemoteConfig(enabled = true, canDrive = true)
        assertEquals(RemoteView.READY, CodeRemote.view(conf, listOf(machine()), sid).first)
        assertEquals(RemoteView.READ_ONLY, CodeRemote.view(conf, listOf(machine { copy(readOnly = true) }), sid).first)
        assertEquals(RemoteView.OFFLINE, CodeRemote.view(conf, listOf(machine { copy(online = false) }), sid).first)
        assertEquals(RemoteView.NOT_ENABLED, CodeRemote.view(conf, listOf(machine { copy(revoked = true) }), sid).first)
        assertEquals(RemoteView.NOT_ENABLED, CodeRemote.view(conf, listOf(machine { copy(armed = false) }), sid).first)
        assertEquals(RemoteView.WATCH_ONLY, CodeRemote.view(RemoteConfig(enabled = true, canDrive = false), listOf(machine()), sid).first)
        // a machine whose live session is another one is not this session's
        assertEquals(RemoteView.OFF, CodeRemote.view(conf, listOf(machine { copy(session = "cli-bbbbbbbbbbbbbbbbbbbbbbbb") }), sid).first)
        assertEquals(RemoteView.NOT_LIVE, CodeRemote.view(conf, listOf(machine { copy(session = "") }), sid, name = "mac").first)
    }

    @Test fun bodiesAreClosedShapesAndAutoModesCarryTheConfirmation() {
        val p = CodeRemote.promptBody(sid, "hi", "n1")
        assertEquals(setOf("kind", "session", "text", "nonce"), p.keys)
        assertEquals(setOf("kind", "session", "nonce"), CodeRemote.interruptBody(sid, "n2").keys)
        assertEquals(setOf("kind", "session", "mode", "nonce"), CodeRemote.modeBody(sid, "plan", "n3").keys)
        assertEquals(JsonPrimitive(true), CodeRemote.modeBody(sid, "full_auto", "n4")["auto_confirmed"])
        assertEquals(JsonPrimitive(true), CodeRemote.modeBody(sid, "semi_auto", "n5")["auto_confirmed"])
        assertTrue(CodeRemote.needsConfirm("full_auto") && !CodeRemote.needsConfirm("classic") && !CodeRemote.needsConfirm("plan"))
        val q = "q_" + "0".repeat(20)
        val a = CodeRemote.answerBody(sid, q, allow = true, remember = true, nonce = "n6")
        assertEquals(JsonPrimitive("allow"), a["decision"])
        assertEquals(JsonPrimitive(true), a["remember"])
        assertNull(CodeRemote.answerBody(sid, q, allow = false, remember = true, nonce = "n7")["remember"], "remember only goes with a yes")
        assertEquals(listOf("classic", "plan", "semi_auto", "full_auto"), CodeRemote.MODES)
    }

    @Test fun aNonceIsEightToFortySafeCharacters() {
        var n = 0L
        val a = CodeRemote.nonce({ n += 987654321L; n }, 1_800_000_000_000L)
        assertTrue(a.length in 8..40 && a.all { it.isLetterOrDigit() })
        assertTrue(CodeRemote.nonce({ 0L }, 0L).length >= 8)
    }

    @Test fun framesParseAndAnythingOddIsDropped() {
        val m = CodeRemote.parseFrame("mirror", """{"id":"e1","seq":3,"kind":"message","body":{"role":"user","text":"x"}}""") as RemoteFrame.Mirror
        assertEquals(3, m.event.seq)
        assertNull(CodeRemote.parseFrame("mirror", """{"seq":3}"""))
        val st = CodeRemote.parseFrame("state", """{"state":"waiting","mode":"plan","machine":"mac","online":true,"can_drive":true,"future":1}""") as RemoteFrame.State
        assertEquals(listOf("waiting", "plan", "mac"), listOf(st.state, st.mode, st.machine))
        assertTrue(st.online && st.canDrive)
        assertEquals("offline", (CodeRemote.parseFrame("state", """{"state":"<b>","mode":"bypass"}""") as RemoteFrame.State).state)
        assertEquals("", (CodeRemote.parseFrame("state", """{"state":"idle","mode":"bypass"}""") as RemoteFrame.State).mode)
        val r = CodeRemote.parseFrame("request", """{"id":"q_x","kind":"command","command":"ls","cwd":"/p","status":"open","expires_in":30}""") as RemoteFrame.Request
        assertEquals(30, r.request.expiresIn)
        assertNull(CodeRemote.parseFrame("request", """{"status":"open"}"""))
        assertEquals("done", (CodeRemote.parseFrame("ack", """{"id":"r_x","status":"done"}""") as RemoteFrame.Ack).status)
        assertNull(CodeRemote.parseFrame("weird", "{}"))
        assertNull(CodeRemote.parseFrame("state", "not json"))
        assertNull(CodeRemote.parseFrame(null, "{}"))
    }

    @Test fun requestsOpenAndCloseAndRunOutOnThePhonesClock() {
        val r = RemoteRequest(id = "q_1", command = "ls", status = "open", expiresIn = 45)
        val open = CodeRemote.applyRequest(emptyList(), r)
        assertEquals(1, open.size)
        assertEquals(0, CodeRemote.applyRequest(open, r.copy(status = "allowed")).size)
        assertEquals(1, CodeRemote.applyRequest(open, r.copy(command = "ls -la")).size, "an update replaces it")
        assertTrue(CodeRemote.answerable(r, 1_000, 1_000 + 44_000))
        assertFalse(CodeRemote.answerable(r, 1_000, 1_000 + 45_000))
        assertFalse(CodeRemote.answerable(r.copy(status = "denied"), 1_000, 2_000))
    }

    @Test fun theRequestBecomesTheCardERICodeAlreadyHas() {
        val c = CodeRemote.toCard(RemoteRequest(id = "q_1", command = "git push origin main", expiresIn = 45), 10_000, "ERI asks", "Yes for this session")
        assertEquals("pending", c.status)
        assertEquals("git push origin main", c.paramsText)
        assertEquals(55_000L, c.expiresMillis)
        assertTrue(c.canApprove && c.canRemember && c.actionable(20_000))
        assertFalse(c.actionable(56_000))
    }

    @Test fun theConfigAndMachinesDecodeFromTheServersJson() {
        val conf = BrainJson.decodeFromString(RemoteConfig.serializer(), """{"enabled":true,"ttl_s":60,"can_drive":true,"web_sender":false,"modes":["classic"]}""")
        assertTrue(conf.enabled && conf.canDrive && !conf.webSender)
        val ms = BrainJson.parseToJsonElement("""{"results":[{"id":"m_1","name":"mac","armed":true,"online":true,"session":"cli-x","state":"running","mode":"plan","read_only":false,"future":1}]}""").jsonObject
        val m = BrainJson.decodeFromJsonElement(io.github.enricof64.eri.shared.history.RemoteMachineList.serializer(), ms).results.single()
        assertEquals(listOf("running", "plan", false), listOf(m.state, m.mode, m.readOnly))
    }
}
