// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.assist.voice

/**
 * Quanta voce VERA c'è in un turno a voce, per decidere se mandarlo a Whisper.
 *
 * Il problema (13/10, «un "grazie" a caso»): la conversazione resta in ascolto
 * dopo ogni risposta e il turno si apre con 160 ms di "voce" secondo Silero.
 * Un colpo di tosse, un "mh", una sillaba della TV, la coda della voce di ERI
 * bastano; il turno si chiude dopo 640 ms di silenzio e Whisper, su un secondo
 * e mezzo quasi senza parole, scrive una chiusura da sottotitoli: "Grazie.",
 * "Grazie a tutti.". Misurato (brain-assist/scripts/stt-eval): le invenzioni
 * nascono da turni con <= 320 ms di voce; un "Grazie." detto davvero ne ha
 * almeno 450.
 *
 * Il telefono sa più del server: conta solo i frame che sono voce (Silero),
 * voce DI CHI PARLA AL TELEFONO ([NearFieldGate]) e più forti del rumore di
 * fondo di almeno [marginDb] dB. Il fondo si impara dai frame che la VAD dice
 * "non voce" (scende subito, risale in fretta); i frame "voce" lo alzano solo
 * piano, così un brusio continuo — bar, ventola, strada — finisce per valere
 * come fondo e non come voce vicina, e la voce dell'utente non alza il fondo.
 *
 * Se a fine turno (fine automatica, non il tasto) ci sono meno di
 * [minSpeechMs] ms di voce così, il turno si scarta: niente `audio_end`, il
 * server riceve `cancel` e la conversazione torna in ascolto senza dire nulla.
 * [minSpeechMs] = 0 spegne il controllo (com'era prima).
 *
 * Pura (niente orologio, niente piattaforma): si prova con dei frame a copione.
 */
class SpeechEvidence(
    private val frameMs: Int = 32,
    val minSpeechMs: Int = 192,
    private val marginDb: Double = 10.0,
    /** Risalita del fondo sui frame "non voce", in dB per frame (0,3 ≈ 9 dB al secondo). */
    private val riseDb: Double = 0.3,
    /** Risalita del fondo sui frame "voce" (0,03 ≈ 1 dB al secondo: un brusio continuo). */
    private val speechRiseDb: Double = 0.03,
) {
    private var floor: Double? = null
    private var strongFrames = 0

    /** Livello stimato del rumore di fondo (dBFS), null finché non si è sentito un frame "non voce". */
    val floorDb: Double? get() = floor

    /** Voce vicina e sopra il fondo contata nel turno, in ms. */
    val speechMs: Int get() = strongFrames * frameMs

    /** Il turno ha abbastanza voce vera per andare a Whisper? */
    val enough: Boolean get() = minSpeechMs <= 0 || speechMs >= minSpeechMs

    /** Ogni frame del microfono, anche fuori dai turni: aggiorna il fondo. `speech` = verdetto della VAD. */
    fun observe(db: Double, speech: Boolean) {
        if (db <= -90.0) return              // zeri digitali (cambio di modalità audio): non sono "fondo"
        val f = floor
        floor = when {
            // si comincia solo da un frame di non-voce: chi apre ERI parlando
            // non deve diventare il "fondo" (la voce varrebbe zero)
            f == null -> if (speech) return else db
            db < f -> f + (db - f) * 0.3     // scende in fretta
            else -> f + minOf(db - f, if (speech) speechRiseDb else riseDb)
        }
    }

    /** Il frame (già visto da [observe]) è voce vera dell'utente? `userSpeech` = Silero + near-field. */
    fun isStrong(userSpeech: Boolean, db: Double): Boolean {
        if (!userSpeech) return false
        val f = floor ?: return true         // fondo ignoto (solo zeri finora): conta la VAD
        return db >= f + marginDb
    }

    /** Inizio di un turno: si azzera il conto (il fondo resta). */
    fun startTurn(strongInPreRoll: Int = 0) {
        strongFrames = strongInPreRoll
    }

    fun count(strong: Boolean) {
        if (strong) strongFrames++
    }

    fun reset() {
        floor = null; strongFrames = 0
    }
}
