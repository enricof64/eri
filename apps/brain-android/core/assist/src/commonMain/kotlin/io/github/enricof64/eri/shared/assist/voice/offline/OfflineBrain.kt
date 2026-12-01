// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.assist.voice.offline

import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.model.Risk
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject

/**
 * Chi RISPONDE quando il turno gira sul telefono. È il punto d'aggancio col
 * lavoro di P4a (modello locale + router a 4 livelli, SPEC §4.B): il router
 * implementa questa interfaccia (livelli 0-1) e la passa a [LocalAssistTransport].
 * La voce (STT prima, TTS dopo) è di P4b e resta fuori da qui.
 *
 * Contratto:
 * - [reply] scrive la risposta a pezzi con [OfflineReplySink.delta] (il TTS
 *   parte alla prima frase completa) e ritorna quando ha finito;
 * - può chiedere strumenti del telefono con [OfflineReplySink.deviceAction]
 *   (stesso Device Agent e stesse conferme del percorso server);
 * - viene cancellato (coroutine) al barge-in o a `cancel`.
 */
interface OfflineBrain {
    suspend fun reply(turn: OfflineTurn, sink: OfflineReplySink)
}

data class OfflineTurn(
    val turnId: String,
    /** Testo dell'utente (trascrizione locale o scritto). */
    val text: String,
    /** Lingua in cui rispondere (vedi [LanguagePick]). */
    val lang: VoiceLang,
    /** Perché siamo sul telefono: privata, niente rete, rete lenta… */
    val reason: RouteReason,
    /** L'ultimo `context` mandato dalla sessione (ora, app in primo piano, schermo filtrato). */
    val context: ClientMessage.Context? = null,
    /** Turni precedenti di QUESTA sessione locale, (utente, risposta). */
    val history: List<Pair<String, String>> = emptyList(),
)

data class ActionOutcome(val ok: Boolean, val result: JsonElement? = null, val error: String? = null)

interface OfflineReplySink {
    /** Un pezzo della risposta (si sente appena forma una frase). */
    suspend fun delta(text: String)

    /** Riga breve mostrabile, es. «Imposto il timer…». */
    suspend fun status(text: String)

    /** Esegue uno strumento del telefono (timer, torcia…) e aspetta l'esito. */
    suspend fun deviceAction(name: String, args: JsonObject, risk: Risk = Risk.LOW, confirmText: String? = null): ActionOutcome

    /** ERI ha fatto una domanda: la conversazione resta in ascolto più a lungo. */
    fun expectFollowup(value: Boolean = true)

    /** Etichetta per le misure (`timings.model`), es. "locale:regole" o "locale:gemma-e2b". */
    fun engine(name: String)
}

/**
 * Il cervello di ripiego finché il modello locale (P4a) non c'è: dichiara di
 * essere offline e ripete ciò che ha capito, così almeno la voce si prova
 * (STT e TTS veri) e l'utente sa perché ERI non sa rispondere.
 */
class EchoOfflineBrain : OfflineBrain {
    override suspend fun reply(turn: OfflineTurn, sink: OfflineReplySink) {
        sink.engine("locale:eco")
        val said = turn.text.trim().take(200)
        sink.delta(
            when (turn.lang) {
                VoiceLang.IT -> "Qui sul telefono non ho ancora un modello per rispondere. Ho capito: «$said»."
                VoiceLang.FR -> "Je n'ai pas encore de modèle sur le téléphone pour répondre. J'ai compris : « $said »."
                VoiceLang.EN -> "I don't have a model on the phone to answer yet. I heard: \"$said\"."
            },
        )
    }
}
