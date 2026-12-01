// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.assist.voice

/**
 * Decide se la voce sentita mentre ERI parla è l'utente (barge-in) o l'eco di
 * ERI stessa dall'altoparlante.
 *
 * Il caso reale sul telefono di prova (06/10): col vivavoce il microfono sentiva la voce di
 * ERI, Silero la riconosceva come voce (lo è) e dopo 320 ms ERI si interrompeva
 * da sola. La VAD da sola non può distinguere: serve il confronto col livello.
 *
 * Mentre l'altoparlante suona ([outLevel] > [quiet]):
 * - i primi [calibrationMs] servono solo a misurare il livello dell'eco;
 * - poi conta come "utente" solo un frame con voce E più forte dell'eco
 *   stimata di almeno [margin] (scala di [Pcm.level], 0,1 ≈ 4 dB);
 * - ogni frame che non conta aggiorna la stima dell'eco (media mobile), così
 *   il gate segue il volume e la stanza;
 * - servono [echoSpeechMs] consecutivi (più dei [speechMs] normali).
 * Quando ERI tace (sta pensando, o fra due frasi) vale la regola normale.
 */
class BargeInGate(
    private val frameMs: Int = 32,
    private val speechMs: Int = 320,
    private val echoSpeechMs: Int = 560,
    private val calibrationMs: Int = 384,
    private val margin: Float = 0.18f,
    private val quiet: Float = 0.02f,
) {
    private var run = 0
    private var echo = 0f
    private var playingMs = 0

    /** Consecutive frames counted as the user up to the last [onFrame] (0 = none). */
    val runFrames: Int get() = run

    fun reset() {
        run = 0; echo = 0f; playingMs = 0
    }

    /** true = l'utente sta parlando sopra ERI: interrompere. */
    fun onFrame(speech: Boolean, micLevel: Float, outLevel: Float): Boolean {
        if (outLevel <= quiet) {
            playingMs = 0
            run = if (speech) run + 1 else 0
            return run * frameMs >= speechMs
        }
        if (playingMs < calibrationMs) {
            playingMs += frameMs
            echo = maxOf(echo, micLevel)
            run = 0
            return false
        }
        val user = speech && micLevel >= echo + margin
        if (user) run++ else {
            run = 0
            echo = echo * 0.9f + micLevel * 0.1f
        }
        return run * frameMs >= echoSpeechMs
    }
}
