// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.assist.voice.offline

import android.content.Context
import android.util.Log
import io.github.enricof64.eri.BuildConfig
import io.github.enricof64.eri.assist.voice.TrackPlayback
import io.github.enricof64.eri.assist.voice.WavFileCapture
import io.github.enricof64.eri.shared.assist.voice.Pcm
import io.github.enricof64.eri.shared.assist.voice.offline.Resample
import io.github.enricof64.eri.shared.assist.voice.offline.VoiceLang
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.io.File

/**
 * Prove dalla scheda «Voce offline» (e misure per PROGRESS.md): una frase
 * detta con la voce locale, e — se c'è il WAV di prova della build di debug —
 * la trascrizione locale di quel file. Ogni prova scrive una riga `MISURA`
 * nel log (`adb logcat -s BrainVoice`).
 */
object VoiceSelfTest {
    private const val TAG = "BrainVoice"

    private fun sample(lang: VoiceLang) = when (lang) {
        VoiceLang.IT -> "Ciao, sono ERI. Questa è la mia voce sul telefono, senza rete."
        VoiceLang.FR -> "Bonjour, je suis ERI. Voici ma voix sur le téléphone, sans réseau."
        VoiceLang.EN -> "Hi, I'm ERI. This is my voice on the phone, with no network."
    }

    /** Dice una frase di prova; ritorna una riga leggibile con i tempi. */
    suspend fun speak(voice: OfflineVoice, lang: VoiceLang): String {
        val engine = voice.ttsChain.firstOrNull { it.supports(lang) } ?: return "Nessuna voce per ${lang.displayName}"
        val player = TrackPlayback()
        val t0 = System.nanoTime()
        var first: Long? = null
        var samples = 0L
        return try {
            player.start(24_000)
            engine.synthesize(sample(lang), lang).collect { chunk ->
                if (first == null) first = (System.nanoTime() - t0) / 1_000_000
                val pcm = Resample.linear(chunk.pcm, chunk.sampleRate, 24_000)
                samples += pcm.size
                player.write(Pcm.toBytes(pcm))
            }
            val total = (System.nanoTime() - t0) / 1_000_000
            player.drain()
            val audioMs = samples * 1000 / 24_000
            Log.i(TAG, "MISURA offline prova_tts motore=${engine.name} lingua=${lang.code} 1°audio=$first ms sintesi=$total ms audio=$audioMs ms")
            "${engine.name}: primo audio ${first} ms, ${audioMs} ms di voce sintetizzati in $total ms"
        } catch (e: Exception) {
            "Voce ${engine.name} fallita: ${e.message}"
        } finally {
            player.release()
        }
    }

    /** Il WAV di prova (solo debug), se c'è. */
    fun testWav(context: Context): File? = if (BuildConfig.DEBUG) {
        context.getExternalFilesDir(null)?.let { File(it, "voice-test.wav") }?.takeIf { it.isFile }
    } else null

    /** Trascrive il WAV di prova con lo STT locale (due volte: a freddo e a caldo). */
    suspend fun transcribe(context: Context, voice: OfflineVoice): String {
        val wav = testWav(context) ?: return "Manca voice-test.wav (adb push … /sdcard/Android/data/<pacchetto>/files/)"
        if (!voice.stt.isAvailable()) return "Modello di trascrizione non scaricato"
        val pcm = withContext(Dispatchers.IO) { WavFileCapture.readWav16kMono(wav) }
        val audioMs = pcm.size / 16
        val t0 = System.nanoTime()
        voice.stt.warmUp()
        val loadMs = (System.nanoTime() - t0) / 1_000_000
        val cold = voice.stt.transcribe(pcm, 16_000, voice.voiceLang())
        val warm = voice.stt.transcribe(pcm, 16_000, voice.voiceLang())
        Log.i(TAG, "MISURA offline prova_stt audio=$audioMs ms caricamento=$loadMs ms 1ª=${cold.ms} ms 2ª=${warm.ms} ms testo=«${warm.text}»")
        return "«${warm.text}» — ${audioMs} ms di audio trascritti in ${warm.ms} ms (prima volta ${cold.ms} ms, caricamento $loadMs ms)"
    }
}
