// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.assist.voice

/**
 * Parametri del rilevamento di inizio e fine del parlato.
 *
 * La VAD (Silero sul telefono) dà un sì/no per ogni frame da [frameMs]; questi
 * numeri decidono quando quel sì/no diventa «l'utente ha cominciato» e «l'utente
 * ha finito». Sono in commonMain perché sono logica, non piattaforma: iOS userà
 * gli stessi.
 */
data class EndpointerConfig(
    /** Durata di un frame: 512 campioni a 16 kHz = 32 ms (finestra di Silero). */
    val frameMs: Int = 32,
    /** Voce continua necessaria per aprire un turno (filtra colpi di tosse e clic). */
    val speechStartMs: Int = 96,
    /**
     * Silenzio dopo la voce che chiude il turno. È il prezzo fisso della latenza
     * percepita: ogni millisecondo qui si somma al tempo di risposta. 640 ms
     * tollera le pause normali dentro una frase italiana senza tagliarla.
     */
    val endSilenceMs: Int = 640,
    /** Tetto di una singola domanda; il server accetta fino a 60 s. */
    val maxUtteranceMs: Int = 20_000,
    /** Audio tenuto da parte prima dell'inizio rilevato, così la prima sillaba non si perde. */
    val preRollMs: Int = 480,
) {
    val preRollFrames: Int get() = (preRollMs / frameMs).coerceAtLeast(1)
}

enum class EndpointEvent { NONE, SPEECH_START, SPEECH_END, MAX_LENGTH, NO_SPEECH_TIMEOUT }

/**
 * Macchina a stati del parlato, frame per frame. Pura (niente orologio, niente
 * thread): il tempo è il numero di frame visti, quindi si prova in modo
 * deterministico e funziona uguale con il microfono vero o con un WAV.
 */
class Endpointer(val config: EndpointerConfig = EndpointerConfig()) {
    private var inSpeech = false
    private var speechRun = 0
    private var silenceRun = 0
    private var elapsedMs = 0L
    private var utteranceMs = 0L
    private var timeoutMs: Long? = null
    private var startMs: Int = config.speechStartMs
    private var endMs: Int = config.endSilenceMs

    val speaking: Boolean get() = inSpeech

    /** Silence heard since the last voice frame of the open utterance (0 outside one). */
    val silenceMs: Int get() = if (inSpeech) silenceRun * config.frameMs else 0

    /**
     * SPEC §161: the silence that closes THIS utterance (the server's
     * end-of-utterance hint: shorter when the sentence reads finished, longer
     * when it clearly is not); null = [EndpointerConfig.endSilenceMs] again.
     * Reset at every [arm] / [forceSpeech].
     */
    fun setEndSilence(ms: Int?) {
        endMs = ms ?: config.endSilenceMs
    }

    /**
     * Ricomincia ad aspettare l'inizio del parlato; `timeoutMs` null = aspetta per sempre.
     * `speechStartMs` sostituisce [EndpointerConfig.speechStartMs] per questa attesa.
     */
    fun arm(timeoutMs: Long?, speechStartMs: Int? = null) {
        inSpeech = false; speechRun = 0; silenceRun = 0; elapsedMs = 0; utteranceMs = 0
        endMs = config.endSilenceMs
        this.timeoutMs = timeoutMs
        startMs = speechStartMs ?: config.speechStartMs
    }

    /** Il turno è già aperto (barge-in): si cerca solo la fine. */
    fun forceSpeech() {
        inSpeech = true; silenceRun = 0; utteranceMs = 0; elapsedMs = 0; timeoutMs = null
        endMs = config.endSilenceMs
    }

    fun onFrame(speech: Boolean): EndpointEvent {
        val f = config.frameMs
        elapsedMs += f
        if (!inSpeech) {
            speechRun = if (speech) speechRun + 1 else 0
            if (speechRun * f >= startMs) {
                inSpeech = true
                silenceRun = 0
                utteranceMs = speechRun.toLong() * f
                return EndpointEvent.SPEECH_START
            }
            val t = timeoutMs
            if (t != null && elapsedMs >= t && speechRun == 0) return EndpointEvent.NO_SPEECH_TIMEOUT
            return EndpointEvent.NONE
        }
        utteranceMs += f
        silenceRun = if (speech) 0 else silenceRun + 1
        if (silenceRun * f >= endMs) {
            inSpeech = false; speechRun = 0
            return EndpointEvent.SPEECH_END
        }
        if (utteranceMs >= config.maxUtteranceMs) {
            inSpeech = false; speechRun = 0
            return EndpointEvent.MAX_LENGTH
        }
        return EndpointEvent.NONE
    }
}
