// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.assist.voice

/**
 * Per la FINE del turno conta solo la voce di chi parla al telefono, non quella
 * delle persone intorno.
 *
 * Il problema (ambienti rumorosi, 11/10): Silero riconosce come voce anche il
 * brusio di un bar o di un ufficio. Con la sola VAD, dopo che l'utente ha finito
 * la frase il turno resta aperto finché parla qualcun altro (fino al tetto di
 * 20 s) e a Whisper arriva la domanda MESCOLATA alle chiacchiere altrui: la
 * trascrizione esce sbagliata o con pezzi inventati.
 *
 * Chi parla al telefono è molto più vicino al microfono delle voci intorno:
 * qualche decina di cm contro qualche metro, cioè 15-25 dB di differenza. Il
 * gate stima il livello della voce dell'utente (media dei frame di voce del
 * turno) e, una volta stimato, conta come "voce" solo i frame non più bassi di
 * [dropDb] dB. Un frame di voce molto più debole è "voce di qualcun altro" e,
 * ai fini della fine del turno, vale come silenzio.
 *
 * Prudenze, perché tagliare l'utente a metà frase è peggio di un turno lungo:
 * - si decide solo dopo [warmupFrames] frame di voce dell'utente;
 * - la stima segue l'utente se abbassa la voce: ogni frame scartato la fa
 *   scendere di [decayDb] (1,5 dB al secondo: abbastanza lento da non
 *   adeguarsi al brusio durante i 640 ms di fine frase, abbastanza da seguire
 *   chi si allontana dal telefono);
 * - [dropDb] = 0 spegne il gate (VAD pura, come prima).
 * Non tocca l'apertura del turno né l'audio mandato al server: cambia solo
 * QUANDO si chiude.
 */
class NearFieldGate(
    private val dropDb: Double = 20.0,
    private val warmupFrames: Int = 6,
    private val decayDb: Double = 0.05,
) {
    private var userDb = -96.0
    private var userFrames = 0

    /** Frame di voce scartati perché lontani (per il log del turno). */
    var dropped = 0
        private set

    /** Livello stimato della voce dell'utente in dBFS, null se non ancora stimato. */
    val userLevelDb: Double? get() = if (userFrames > 0) userDb else null

    fun reset() {
        userDb = -96.0; userFrames = 0; dropped = 0
    }

    /**
     * SPEC §174: could a frame at [db] be the user's voice? Read-only (the
     * estimate is not touched): true until the user's level is known, or
     * with the gate off. For the barge-in, after the turn closed.
     */
    fun isNear(db: Double): Boolean = dropDb <= 0.0 || userFrames < warmupFrames || db >= userDb - dropDb

    /**
     * [speech] = verdetto della VAD, [db] = livello del frame (Pcm.dbfs). true = voce dell'utente.
     *
     * [strong] (default true = come prima): il frame è voce sopra il fondo di almeno
     * il margine di [SpeechEvidence]. Un frame di voce NON forte durante il
     * riscaldamento (brusio lontano prima che l'utente cominci) conta come utente ma non
     * entra nella stima del livello: altrimenti la stima parte dal brusio e
     * l'utente che parla piano dopo viene scartato (diagnosi del 08/12).
     */
    fun onFrame(speech: Boolean, db: Double, strong: Boolean = true): Boolean {
        if (!speech) return false
        if (dropDb <= 0.0) return true
        if (!strong && userFrames < warmupFrames) return true
        if (userFrames >= warmupFrames && db < userDb - dropDb) {
            dropped++
            userDb -= decayDb
            return false
        }
        userFrames++
        // media mobile: i primi frame pesano di più, poi una finestra di ~16 frame (0,5 s)
        val w = 1.0 / minOf(userFrames, 16)
        userDb = if (userFrames == 1) db else userDb + (db - userDb) * w
        return true
    }
}
