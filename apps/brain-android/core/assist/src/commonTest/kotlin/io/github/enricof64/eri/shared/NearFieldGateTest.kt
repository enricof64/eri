// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.assist.voice.EndpointEvent
import io.github.enricof64.eri.shared.assist.voice.Endpointer
import io.github.enricof64.eri.shared.assist.voice.EndpointerConfig
import io.github.enricof64.eri.shared.assist.voice.NearFieldGate
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNotNull
import kotlin.test.assertTrue

class NearFieldGateTest {

    /** Turno in streaming come in AssistVoiceSession: VAD → gate → endpointer. Ritorna il frame di chiusura. */
    private fun closeFrame(gate: NearFieldGate, frames: List<Pair<Boolean, Double>>): Int? {
        val e = Endpointer(EndpointerConfig(frameMs = 32, endSilenceMs = 640, maxUtteranceMs = 20_000))
        e.forceSpeech()
        frames.forEachIndexed { i, (speech, db) ->
            val ev = e.onFrame(gate.onFrame(speech, db))
            if (ev == EndpointEvent.SPEECH_END || ev == EndpointEvent.MAX_LENGTH) return i
        }
        return null
    }

    @Test fun backgroundChatterDoesNotKeepTheTurnOpen() {
        // 1,5 s di utente a -22 dBFS, poi un bar: Silero dice "voce" a -46 dBFS per 10 s
        val user = List(47) { true to -22.0 + (it % 5) }
        val bar = List(312) { true to -46.0 + (it % 3) }
        val gate = NearFieldGate()
        val end = closeFrame(gate, user + bar)
        assertNotNull(end)
        // chiude dopo i 640 ms di "silenzio" (20 frame) dalla fine dell'utente, non dopo 10 s
        assertEquals(47 + 19, end)
        assertTrue(gate.dropped >= 20)
        // senza gate (VAD pura) il turno resta aperto fino al tetto dei 20 s
        assertEquals(null, closeFrame(NearFieldGate(dropDb = 0.0), user + bar))
    }

    @Test fun quieterWordsOfTheUserAreNotCut() {
        // la voce scende di 12 dB a fine frase ("...in cucina"): resta voce dell'utente
        val frames = List(30) { true to -20.0 } + List(20) { true to -32.0 } + List(25) { false to -60.0 }
        val gate = NearFieldGate()
        assertEquals(30 + 20 + 19, closeFrame(gate, frames))
        assertEquals(0, gate.dropped)
    }

    @Test fun gateFollowsTheUserLoweringTheVoice() {
        val gate = NearFieldGate(dropDb = 20.0, decayDb = 0.05)
        repeat(10) { assertTrue(gate.onFrame(true, -20.0)) }
        // l'utente si allontana dal telefono: -45 dBFS per un po'
        var accepted = 0
        repeat(300) { if (gate.onFrame(true, -45.0)) accepted++ }
        assertTrue(accepted > 150, "dopo qualche secondo la stima si adegua (accettati $accepted)")
    }

    @Test fun nothingIsDecidedBeforeWarmupAndSilenceIsNeverSpeech() {
        val gate = NearFieldGate(warmupFrames = 6)
        assertFalse(gate.onFrame(false, -10.0))
        repeat(3) { assertTrue(gate.onFrame(true, -20.0)) }
        assertTrue(gate.onFrame(true, -60.0))   // ancora in riscaldamento: si accetta
    }

    @Test fun followupNeedsLongerSpeechToOpen() {
        val e = Endpointer(EndpointerConfig(frameMs = 32, speechStartMs = 96))
        e.arm(null, speechStartMs = 160)
        repeat(4) { assertEquals(EndpointEvent.NONE, e.onFrame(true)) }   // 128 ms: un rumore breve non apre
        assertEquals(EndpointEvent.SPEECH_START, e.onFrame(true))         // 160 ms
        e.arm(null)
        repeat(2) { assertEquals(EndpointEvent.NONE, e.onFrame(true)) }
        assertEquals(EndpointEvent.SPEECH_START, e.onFrame(true))         // 96 ms: prima apertura invariata
    }

    @Test fun faintChatterBeforeTheUserDoesNotSetTheLevel() {
        val g = NearFieldGate()
        repeat(10) { assertTrue(g.onFrame(true, -45.0, strong = false)) }   // counted as voice, not learned
        kotlin.test.assertNull(g.userLevelDb)
        repeat(8) { assertTrue(g.onFrame(true, -20.0, strong = true)) }
        assertEquals(-20.0, g.userLevelDb!!, 0.5)
        assertFalse(g.onFrame(true, -50.0, strong = false), "far voice is dropped once the user's level is known")
    }
}
