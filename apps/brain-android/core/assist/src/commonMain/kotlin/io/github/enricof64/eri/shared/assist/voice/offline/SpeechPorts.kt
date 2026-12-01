// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.assist.voice.offline

import kotlinx.coroutines.flow.Flow

// P4 «voce offline» (SPEC §4.C): le porte della voce SUL TELEFONO.
//
// Online la voce non passa da qui: il server fa STT + modello + TTS dentro il
// turno del WebSocket (SPEC §1.3) e l'implementazione «Server*» del SPEC è
// semplicemente `AssistSocket`. Queste interfacce servono quando il server non
// c'è (offline, rete scarsa) o non si vuole (modalità privata): l'Android le
// implementa con sherpa-onnx (Parakeet per lo STT, Piper per la voce, KWS per
// parola di attivazione) e, per la voce, col TTS di sistema come ultimo ripiego.

/** Le tre lingue della voce offline. [code] è quello di `hello.lang` (SPEC §1.3). */
enum class VoiceLang(val code: String, val displayName: String) {
    IT("it", "Italiano"),
    FR("fr", "Français"),
    EN("en", "English");

    companion object {
        /** "it", "it-IT", "fr_FR", "EN"… → la lingua; null se non è una delle tre. */
        fun fromCode(code: String?): VoiceLang? {
            val c = code?.trim()?.lowercase()?.take(2) ?: return null
            return entries.firstOrNull { it.code == c }
        }
    }
}

/** Esito di una trascrizione locale. [lang] è quella rilevata dal modello, se la dice. */
data class SttResult(val text: String, val lang: VoiceLang? = null, val ms: Long? = null)

/** Riconoscimento vocale sul telefono: un'utterance intera (già tagliata dall'Endpointer). */
interface SpeechToText {
    /** Il modello è scaricato e caricabile (non vuol dire già in memoria). */
    fun isAvailable(): Boolean

    /** Carica il modello in anticipo (pochi secondi la prima volta): da chiamare appena si va offline. */
    suspend fun warmUp() {}

    /**
     * PCM16 mono a [sampleRate] (16 kHz dal microfono) → testo. [hint] è la
     * lingua attesa (profilo); un modello multilingue come Parakeet v3 la
     * rileva da solo e la può ignorare.
     */
    suspend fun transcribe(pcm: ShortArray, sampleRate: Int, hint: VoiceLang?): SttResult

    fun release() {}
}

/** Un pezzo di voce sintetizzata: PCM16 mono a [sampleRate]. */
class TtsChunk(val pcm: ShortArray, val sampleRate: Int)

/** Sintesi vocale sul telefono, frase per frase. */
interface TextToSpeech {
    /** Nome breve per log e misure, es. "piper:it_IT-paola-medium" o "sistema". */
    val name: String

    /** C'è una voce per questa lingua (scaricata, o installata nel sistema). */
    fun supports(lang: VoiceLang): Boolean

    suspend fun warmUp(lang: VoiceLang) {}

    /**
     * Sintetizza UNA frase. Il flusso emette i pezzi appena pronti (Piper li
     * dà a blocchi), così il primo suono parte prima della fine della sintesi.
     * Un errore termina il flusso con un'eccezione: chi chiama passa al ripiego.
     */
    fun synthesize(text: String, lang: VoiceLang): Flow<TtsChunk>

    fun release() {}
}

/** Parola di attivazione (VoicePacks.WAKE_WORD): ascolta frame PCM16 16 kHz e dice quando l'ha sentita. */
interface WakeWord {
    fun isAvailable(): Boolean

    /** Un frame del microfono; true = parola sentita (il rilevatore si azzera da solo). */
    fun accept(frame: ShortArray): Boolean

    fun reset() {}

    fun release() {}
}
