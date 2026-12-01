// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.assist.voice.BargeInGate
import kotlin.test.Test
import kotlin.test.assertFalse
import kotlin.test.assertTrue

class BargeInGateTest {
    private fun feed(g: BargeInGate, n: Int, speech: Boolean, mic: Float, out: Float): Boolean {
        var hit = false
        repeat(n) { if (g.onFrame(speech, mic, out)) hit = true }
        return hit
    }

    @Test fun ERIinSilenzioBastaLaRegolaNormale() {
        val g = BargeInGate()
        assertFalse(feed(g, 9, speech = true, mic = 0.4f, out = 0f)) // 288 ms
        assertTrue(feed(g, 1, speech = true, mic = 0.4f, out = 0f))  // 320 ms
    }

    @Test fun lEcoDiERINonLaInterrompe() {
        val g = BargeInGate()
        // 10 s di eco: Silero dice "voce", livello costante come l'altoparlante
        assertFalse(feed(g, 312, speech = true, mic = 0.55f, out = 0.7f))
    }

    @Test fun lEcoCheOscillaNonBasta() {
        val g = BargeInGate()
        feed(g, 12, speech = true, mic = 0.5f, out = 0.7f) // calibrazione
        var hit = false
        repeat(300) { i -> if (g.onFrame(true, if (i % 3 == 0) 0.62f else 0.5f, 0.7f)) hit = true }
        assertFalse(hit)
    }

    @Test fun lUtenteCheParlaSopraLaInterrompe() {
        val g = BargeInGate()
        feed(g, 30, speech = true, mic = 0.5f, out = 0.7f) // eco
        assertFalse(feed(g, 16, speech = true, mic = 0.8f, out = 0.7f)) // 512 ms
        assertTrue(feed(g, 2, speech = true, mic = 0.8f, out = 0.7f))   // ≥ 560 ms
    }

    @Test fun duranteLaCalibrazioneNonScattaMai() {
        val g = BargeInGate()
        assertFalse(feed(g, 12, speech = true, mic = 1f, out = 0.7f))
    }
}
