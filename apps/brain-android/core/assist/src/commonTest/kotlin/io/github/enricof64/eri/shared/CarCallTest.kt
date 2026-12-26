// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.assist.car.CarCall
import io.github.enricof64.eri.shared.assist.car.CarCallStage
import io.github.enricof64.eri.shared.assist.car.CarMicClosed
import io.github.enricof64.eri.shared.assist.car.CarOrb
import io.github.enricof64.eri.shared.assist.car.PcmRecorder
import io.github.enricof64.eri.shared.assist.car.carPcmFrames
import io.github.enricof64.eri.shared.assist.voice.VoiceExchange
import io.github.enricof64.eri.shared.assist.voice.VoicePhase
import io.github.enricof64.eri.shared.assist.voice.VoiceState
import kotlinx.coroutines.flow.take
import kotlinx.coroutines.flow.toList
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/** SPEC §170: ERI Chat in Android Auto — orb states, status line, end of call, turn-taking, car microphone. */
class CarCallTest {
    private fun st(phase: VoicePhase, mic: Boolean = true) = VoiceState(phase = phase, micAvailable = mic)

    @Test
    fun orbFollowsTheCallAndTheVoicePhase() {
        assertEquals(CarOrb.IDLE, CarCall.orb(CarCallStage.OFF, st(VoicePhase.SPEAKING)))
        assertEquals(CarOrb.THINKING, CarCall.orb(CarCallStage.STARTING, st(VoicePhase.IDLE)))
        assertEquals(CarOrb.ERROR, CarCall.orb(CarCallStage.FAILED, st(VoicePhase.IDLE)))
        val active = mapOf(
            VoicePhase.IDLE to CarOrb.IDLE,
            VoicePhase.CONNECTING to CarOrb.THINKING,
            VoicePhase.LISTENING to CarOrb.LISTENING,
            VoicePhase.HEARING to CarOrb.LISTENING,
            VoicePhase.THINKING to CarOrb.THINKING,
            VoicePhase.SPEAKING to CarOrb.SPEAKING,
            VoicePhase.CONFIRMING to CarOrb.THINKING,
            VoicePhase.ERROR to CarOrb.ERROR,
        )
        for ((p, o) in active) assertEquals(o, CarCall.orb(CarCallStage.ACTIVE, st(p)), "$p")
        // every phase has an orb
        assertEquals(VoicePhase.entries.toSet(), active.keys)
    }

    @Test
    fun aWholeTurnWalksTheOrbThroughItsStates() {
        val phases = listOf(VoicePhase.CONNECTING, VoicePhase.LISTENING, VoicePhase.HEARING, VoicePhase.THINKING,
            VoicePhase.SPEAKING, VoicePhase.LISTENING, VoicePhase.IDLE)
        val orbs = phases.map { CarCall.orb(CarCallStage.ACTIVE, st(it)) }.fold(listOf<CarOrb>()) { acc, o -> if (acc.lastOrNull() == o) acc else acc + o }
        assertEquals(listOf(CarOrb.THINKING, CarOrb.LISTENING, CarOrb.THINKING, CarOrb.SPEAKING, CarOrb.LISTENING, CarOrb.IDLE), orbs)
    }

    @Test
    fun statusLinesInItalian() {
        assertEquals("Tocca «Parla con ERI» e parla", CarCall.view(CarCallStage.OFF, st(VoicePhase.IDLE)).status)
        assertEquals("Mi collego…", CarCall.view(CarCallStage.STARTING, st(VoicePhase.IDLE)).status)
        assertEquals("Ti ascolto…", CarCall.view(CarCallStage.ACTIVE, st(VoicePhase.HEARING)).status)
        assertEquals("Ci penso…", CarCall.view(CarCallStage.ACTIVE, st(VoicePhase.THINKING)).status)
        assertEquals("Cerco sul web…", CarCall.view(CarCallStage.ACTIVE, st(VoicePhase.THINKING).copy(status = "Cerco sul web…")).status)
        assertEquals("ERI sta parlando", CarCall.view(CarCallStage.ACTIVE, st(VoicePhase.SPEAKING)).status)
        assertEquals("In pausa · tocca «Parla con ERI»", CarCall.view(CarCallStage.ACTIVE, st(VoicePhase.IDLE)).status)
        assertTrue(CarCall.view(CarCallStage.FAILED, st(VoicePhase.IDLE), "rete assente").status.startsWith("Non riesco a collegarmi: rete"))
        val noMic = CarCall.view(CarCallStage.OFF, st(VoicePhase.IDLE, mic = false))
        assertTrue(noMic.needsMic)
        assertTrue(noMic.status.contains("microfono"))
    }

    @Test
    fun lastExchangeIsShortAndFallsBackToHistory() {
        assertEquals("", CarCall.lastExchange(VoiceState()))
        val live = VoiceState(transcript = "che tempo fa", answer = "Sole, 18 gradi.")
        assertEquals("Tu: che tempo fa · ERI: Sole, 18 gradi.", CarCall.lastExchange(live))
        val past = VoiceState(history = listOf(VoiceExchange("t1", "ciao", "Ciao!"), VoiceExchange("t2", "a che ora è la cena", "Alle otto.")))
        assertEquals("Tu: a che ora è la cena · ERI: Alle otto.", CarCall.lastExchange(past))
        val long = CarCall.lastExchange(VoiceState(transcript = "x", answer = "parola ".repeat(60)))
        assertTrue(long.length < 110, long)
    }

    @Test
    fun goodbyeEndsTheCallOnlyWhenItIsAllTheUserSaid() {
        listOf("Basta", "basta così", "Ciao ERI!", "ok basta grazie", "va bene, ciao", "Fine", "chiudi la chiamata",
            "abbiamo finito", "au revoir", "bye", "ciao ciao").forEach { assertTrue(CarCall.isGoodbye(it), "«$it»") }
        listOf("", "basta con le notizie, dimmi il meteo", "ciao, che tempo fa?", "fine settimana al mare",
            "chiudi il garage", "grazie", "ok", "ERI").forEach { assertFalse(CarCall.isGoodbye(it), "«$it»") }
    }

    @Test
    fun theCarIsTurnBasedWithoutBargeIn() {
        assertFalse(CarCall.VOICE.bargeIn, "ERI's own voice in the car must not cut her off")
        assertTrue(CarCall.VOICE.continuous, "after an answer ERI listens again by herself")
        assertTrue(CarCall.VOICE.followupMs >= 6_000)
    }

    @Test
    fun tapDependsOnTheStage() {
        assertEquals(CarCall.Tap.START, CarCall.tap(CarCallStage.OFF, st(VoicePhase.IDLE)))
        assertEquals(CarCall.Tap.START, CarCall.tap(CarCallStage.FAILED, st(VoicePhase.IDLE)))
        assertEquals(CarCall.Tap.NOTHING, CarCall.tap(CarCallStage.STARTING, st(VoicePhase.IDLE)))
        assertEquals(CarCall.Tap.TOGGLE, CarCall.tap(CarCallStage.ACTIVE, st(VoicePhase.SPEAKING)), "a tap interrupts ERI")
        assertEquals(CarCall.Tap.TOGGLE, CarCall.tap(CarCallStage.ACTIVE, st(VoicePhase.IDLE)))
        assertEquals(CarCall.Tap.NOTHING, CarCall.tap(CarCallStage.ACTIVE, st(VoicePhase.CONFIRMING)))
        assertEquals(CarCall.Tap.ASK_MIC, CarCall.tap(CarCallStage.OFF, st(VoicePhase.IDLE, mic = false)))
    }

    // ── car microphone adapter ────────────────────────────────────────────

    private class FakeRecorder(private val reads: List<Int>) : PcmRecorder {
        var started = false
        var stopped = false
        private var i = 0
        override fun start() { started = true }
        override fun read(buffer: ByteArray, offset: Int, length: Int): Int {
            val n = reads.getOrElse(i++) { length }
            if (n > 0) for (k in 0 until n) buffer[offset + k] = (k and 0x7F).toByte()
            return n
        }
        override fun stop() { stopped = true }
    }

    @Test
    fun carMicFramesAndAlwaysStops() = runTest {
        val rec = FakeRecorder(listOf(300, 300, 424))
        // 1024 bytes = one frame of 512 samples, whatever the chunking
        val frames = carPcmFrames({ rec }, chunkBytes = 2048, frameSamples = 512).take(2).toList()
        assertEquals(2, frames.size)
        assertEquals(512, frames[0].size)
        assertTrue(rec.started)
        assertTrue(rec.stopped, "the recorder stops when the session closes the microphone")
    }

    @Test
    fun hostClosingTheMicIsAnError() = runTest {
        val rec = FakeRecorder(listOf(1024, -3))
        val e = assertFailsWith<CarMicClosed> { carPcmFrames({ rec }, chunkBytes = 1024, frameSamples = 512).toList() }
        assertEquals(-3, e.code)
        assertTrue(rec.stopped)
    }

    @Test
    fun `a spoken yes never approves risky kinds in the car`() {
        listOf("ops", "credential", "mcp", "finance_write", "mail_intake_tx", "code", "browser").forEach {
            assertFalse(CarCall.spokenApprovalAllowed(it, true, "n0nce"), it)
        }
        assertTrue(CarCall.spokenApprovalAllowed("graph_refresh", true, "n0nce"))
        assertFalse(CarCall.spokenApprovalAllowed("graph_refresh", false, "n0nce"))
        assertFalse(CarCall.spokenApprovalAllowed("graph_refresh", true, null))
    }
}
