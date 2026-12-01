// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.assist.voice.offline

import android.content.Context
import android.os.Bundle
import android.speech.tts.UtteranceProgressListener
import android.util.Log
import io.github.enricof64.eri.shared.assist.voice.Pcm
import io.github.enricof64.eri.shared.assist.voice.offline.TextToSpeech
import io.github.enricof64.eri.shared.assist.voice.offline.TtsChunk
import io.github.enricof64.eri.shared.assist.voice.offline.VoiceLang
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.flow
import kotlinx.coroutines.flow.flowOn
import kotlinx.coroutines.withTimeout
import java.io.File
import java.util.Locale
import java.util.UUID
import android.speech.tts.TextToSpeech as AndroidTts

/**
 * Ultimo ripiego per la voce: il TTS di sistema (su One UI il motore Samsung,
 * che ha voci offline per it/fr/en se scaricate). Lo si usa solo se Piper per
 * quella lingua non c'è o fallisce. La frase si fa scrivere in un WAV
 * temporaneo e si rilegge: così passa dallo stesso AudioTrack (e dallo stesso
 * barge-in) del resto, invece di suonare per conto suo.
 */
class SystemTextToSpeech(context: Context) : TextToSpeech {
    override val name = "sistema"
    private val cache = File(context.cacheDir, "tts-sistema").apply { mkdirs() }
    private val ready = CompletableDeferred<Boolean>()
    private val pending = mutableMapOf<String, CompletableDeferred<Boolean>>()
    private val tts: AndroidTts = AndroidTts(context.applicationContext) { status ->
        ready.complete(status == AndroidTts.SUCCESS)
    }.apply {
        setOnUtteranceProgressListener(object : UtteranceProgressListener() {
            override fun onStart(utteranceId: String?) = Unit
            override fun onDone(utteranceId: String?) { synchronized(pending) { pending.remove(utteranceId) }?.complete(true) }
            @Deprecated("Deprecated in Java")
            override fun onError(utteranceId: String?) { synchronized(pending) { pending.remove(utteranceId) }?.complete(false) }
            override fun onError(utteranceId: String?, errorCode: Int) { synchronized(pending) { pending.remove(utteranceId) }?.complete(false) }
        })
    }

    private fun locale(lang: VoiceLang): Locale = when (lang) {
        VoiceLang.IT -> Locale.ITALY
        VoiceLang.FR -> Locale.FRANCE
        VoiceLang.EN -> Locale.UK
    }

    override fun supports(lang: VoiceLang): Boolean =
        ready.isCompleted && runCatching { tts.isLanguageAvailable(locale(lang)) >= AndroidTts.LANG_AVAILABLE }.getOrDefault(false)

    override fun synthesize(text: String, lang: VoiceLang): Flow<TtsChunk> = flow {
        check(withTimeout(3_000) { ready.await() }) { "TTS di sistema non inizializzato" }
        val id = UUID.randomUUID().toString()
        val out = File(cache, "$id.wav")
        val done = CompletableDeferred<Boolean>()
        synchronized(pending) { pending[id] = done }
        try {
            tts.language = locale(lang)
            val r = tts.synthesizeToFile(text, Bundle(), out, id)
            check(r == AndroidTts.SUCCESS) { "synthesizeToFile=$r" }
            check(withTimeout(15_000) { done.await() }) { "sintesi fallita" }
            val (pcm, rate) = readWav(out)
            emit(TtsChunk(pcm, rate))
        } finally {
            synchronized(pending) { pending.remove(id) }
            out.delete()
        }
    }.flowOn(Dispatchers.IO)

    override fun release() {
        runCatching { tts.shutdown() }
    }

    companion object {
        /** WAV PCM16 mono/stereo → (PCM16 mono, frequenza). */
        fun readWav(file: File): Pair<ShortArray, Int> {
            val bytes = file.readBytes()
            fun le16(o: Int) = (bytes[o].toInt() and 0xFF) or ((bytes[o + 1].toInt() and 0xFF) shl 8)
            fun le32(o: Int) = le16(o) or (le16(o + 2) shl 16)
            var p = 12
            var channels = 1
            var rate = 22_050
            while (p + 8 <= bytes.size) {
                val id = String(bytes, p, 4, Charsets.US_ASCII)
                val len = le32(p + 4)
                if (id == "fmt ") { channels = le16(p + 10); rate = le32(p + 12) }
                if (id == "data") {
                    val end = minOf(bytes.size, p + 8 + len)
                    val all = Pcm.toShorts(bytes.copyOfRange(p + 8, end))
                    val mono = if (channels <= 1) all else ShortArray(all.size / channels) { all[it * channels] }
                    return mono to rate
                }
                p += 8 + len + (len and 1)
            }
            Log.w("BrainVoice", "WAV del TTS di sistema senza dati")
            return ShortArray(0) to rate
        }
    }
}
