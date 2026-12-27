// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared.assist.voice

import kotlinx.coroutines.flow.Flow
import kotlin.math.log10
import kotlin.math.sqrt

// Le «porte» della voce: ciò che la logica comune chiede alla piattaforma.
// Android: AudioRecord, Silero (android-vad), AudioTrack (core:assist androidMain, AndroidAudio.kt: Second Brain e ERI Chat).
// iOS, quando arriverà: AVAudioEngine con le stesse interfacce.

/** Il microfono: PCM16 mono a 16 kHz, a frame di [frameSamples] campioni. */
interface AudioCapture {
    val sampleRate: Int get() = 16_000
    val frameSamples: Int get() = 512

    /**
     * Flusso freddo: il microfono si apre quando si comincia a raccogliere e si
     * chiude quando la raccolta viene cancellata. Un errore (permesso negato,
     * microfono occupato) termina il flusso con un'eccezione.
     */
    fun frames(): Flow<ShortArray>
}

/** Voice Activity Detection per frame: c'è voce umana in questi 32 ms? */
interface VoiceActivityDetector {
    fun isSpeech(frame: ShortArray): Boolean
    fun close() {}
}

/** L'altoparlante: PCM16 mono in streaming, alla frequenza annunciata dal server. */
interface AudioPlayback {
    /** Prepara la riproduzione; chiamato a ogni `audio_start` del server. */
    fun start(sampleRate: Int)

    /** Accoda un pezzo di audio. Non deve bloccare: chi chiama è il ciclo della sessione. */
    fun write(pcm: ByteArray)

    /** Ritorna quando tutto ciò che è stato accodato è stato davvero suonato (o fermato). */
    suspend fun drain()

    /** Ferma subito e butta ciò che resta in coda (barge-in, annulla). */
    fun stop()

    /** Volume di ciò che sta suonando ADESSO, 0..1 (serve al bagliore che «parla»). */
    fun level(): Float = 0f

    /**
     * SPEC §161: how much of the answer started by the last [start] has really
     * been played, in ms (read BEFORE [stop]); null = unknown.
     */
    fun playedMs(): Long? = null

    /**
     * The player tells why an answer it was given could not be heard (the track died, the audio stalled, the
     * route took nothing): a short code, once per answer. Default: never.
     */
    fun setTroubleListener(listener: ((String) -> Unit)?) {}

    /** Plays the last answer again from the start («tap to play» after a trouble); false = nothing to replay. */
    fun replayLast(): Boolean = false

    fun release() {}
}

/**
 * VAD a energia: il ripiego quando Silero non si carica, e quella dei test.
 * Non distingue la voce dal rumore: Silero sì, ed è per questo che è la prima scelta.
 */
class EnergyVad(private val thresholdDb: Double = -38.0) : VoiceActivityDetector {
    override fun isSpeech(frame: ShortArray): Boolean = Pcm.dbfs(frame) > thresholdDb
}

object Pcm {
    /** PCM16 little-endian, il formato dei frame binari del WebSocket (SPEC §1.3). */
    fun toBytes(frame: ShortArray): ByteArray {
        val out = ByteArray(frame.size * 2)
        for (i in frame.indices) {
            val v = frame[i].toInt()
            out[2 * i] = (v and 0xFF).toByte()
            out[2 * i + 1] = ((v shr 8) and 0xFF).toByte()
        }
        return out
    }

    fun toShorts(pcm: ByteArray, length: Int = pcm.size): ShortArray {
        val n = length / 2
        val out = ShortArray(n)
        for (i in 0 until n) {
            out[i] = ((pcm[2 * i].toInt() and 0xFF) or (pcm[2 * i + 1].toInt() shl 8)).toShort()
        }
        return out
    }

    /** PCM16 mono → a WAV file (44-byte RIFF header), what the server's STT accepts as is. */
    fun toWav(pcm: ShortArray, sampleRate: Int = 16_000): ByteArray {
        val data = pcm.size * 2
        val out = ByteArray(44 + data)
        fun str(o: Int, s: String) { for (i in s.indices) out[o + i] = s[i].code.toByte() }
        fun le32(o: Int, v: Int) { for (i in 0 until 4) out[o + i] = ((v shr (8 * i)) and 0xFF).toByte() }
        fun le16(o: Int, v: Int) { for (i in 0 until 2) out[o + i] = ((v shr (8 * i)) and 0xFF).toByte() }
        str(0, "RIFF"); le32(4, 36 + data); str(8, "WAVE")
        str(12, "fmt "); le32(16, 16); le16(20, 1); le16(22, 1)
        le32(24, sampleRate); le32(28, sampleRate * 2); le16(32, 2); le16(34, 16)
        str(36, "data"); le32(40, data)
        toBytes(pcm).copyInto(out, 44)
        return out
    }

    /** Livello in dBFS (−96 = silenzio digitale, 0 = fondo scala). */
    fun dbfs(frame: ShortArray, from: Int = 0, to: Int = frame.size): Double {
        if (to <= from) return -96.0
        var sum = 0.0
        for (i in from until to) {
            val s = frame[i].toDouble()
            sum += s * s
        }
        val rms = sqrt(sum / (to - from)) / 32768.0
        return if (rms <= 1e-6) -96.0 else 20 * log10(rms)
    }

    /** dBFS → 0..1 per le animazioni: −55 dB (stanza silenziosa) = 0, −15 dB (voce vicina) = 1. */
    fun level(frame: ShortArray, from: Int = 0, to: Int = frame.size): Float =
        ((dbfs(frame, from, to) + 55.0) / 40.0).coerceIn(0.0, 1.0).toFloat()
}
