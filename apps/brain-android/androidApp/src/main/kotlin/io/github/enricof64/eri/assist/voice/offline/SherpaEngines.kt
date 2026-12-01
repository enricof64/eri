// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.assist.voice.offline

import android.util.Log
import com.k2fsa.sherpa.onnx.FeatureConfig
import com.k2fsa.sherpa.onnx.KeywordSpotter
import com.k2fsa.sherpa.onnx.KeywordSpotterConfig
import com.k2fsa.sherpa.onnx.OfflineModelConfig
import com.k2fsa.sherpa.onnx.OfflineRecognizer
import com.k2fsa.sherpa.onnx.OfflineRecognizerConfig
import com.k2fsa.sherpa.onnx.OfflineTransducerModelConfig
import com.k2fsa.sherpa.onnx.OfflineTts
import com.k2fsa.sherpa.onnx.OfflineTtsConfig
import com.k2fsa.sherpa.onnx.OfflineTtsModelConfig
import com.k2fsa.sherpa.onnx.OfflineTtsVitsModelConfig
import com.k2fsa.sherpa.onnx.OnlineModelConfig
import com.k2fsa.sherpa.onnx.OnlineStream
import com.k2fsa.sherpa.onnx.OnlineTransducerModelConfig
import io.github.enricof64.eri.shared.assist.voice.offline.Resample
import io.github.enricof64.eri.shared.assist.voice.offline.SpeechToText
import io.github.enricof64.eri.shared.assist.voice.offline.SttResult
import io.github.enricof64.eri.shared.assist.voice.offline.TextToSpeech
import io.github.enricof64.eri.shared.assist.voice.offline.TtsChunk
import io.github.enricof64.eri.shared.assist.voice.offline.VoiceLang
import io.github.enricof64.eri.shared.assist.voice.offline.VoicePacks
import io.github.enricof64.eri.shared.assist.voice.offline.WakeWord
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.channels.awaitClose
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.callbackFlow
import kotlinx.coroutines.flow.flowOn
import kotlinx.coroutines.isActive
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import java.io.File

private const val TAG = "BrainVoice"

/** Thread per lo STT: metà dei core, fra 2 e 4 (il telefono di prova ne ha 8; l'emulatore quelli che gli si danno). */
private fun sttThreads() = (Runtime.getRuntime().availableProcessors() / 2).coerceIn(2, 4)

/**
 * STT sul telefono: NeMo Parakeet TDT 0.6B v3 int8 via sherpa-onnx.
 * Multilingue (25 lingue europee, it/fr/en comprese), la lingua la rileva da
 * solo. Il modello pesa ~640 MB su disco e si carica alla prima richiesta (o a
 * [warmUp]): qualche secondo, poi resta in memoria finché l'app vive.
 */
class SherpaSpeechToText(private val packs: VoicePackStore) : SpeechToText {
    private val lock = Mutex()
    @Volatile private var recognizer: OfflineRecognizer? = null

    override fun isAvailable(): Boolean = packs.isInstalled(VoicePacks.STT_PARAKEET)

    override suspend fun warmUp() {
        if (isAvailable()) withContext(Dispatchers.Default) { lock.withLock { ensure() } }
    }

    private fun ensure(): OfflineRecognizer {
        recognizer?.let { return it }
        val dir = packs.dirOf(VoicePacks.STT_PARAKEET)
        val t0 = System.nanoTime()
        val r = OfflineRecognizer(
            config = OfflineRecognizerConfig(
                featConfig = FeatureConfig(sampleRate = 16_000, featureDim = 80),
                modelConfig = OfflineModelConfig(
                    transducer = OfflineTransducerModelConfig(
                        encoder = File(dir, "encoder.int8.onnx").path,
                        decoder = File(dir, "decoder.int8.onnx").path,
                        joiner = File(dir, "joiner.int8.onnx").path,
                    ),
                    tokens = File(dir, "tokens.txt").path,
                    numThreads = sttThreads(),
                    modelType = "nemo_transducer",
                ),
                decodingMethod = "greedy_search",
            ),
        )
        Log.i(TAG, "MISURA offline caricamento Parakeet=${(System.nanoTime() - t0) / 1_000_000} ms thread=${sttThreads()}")
        recognizer = r
        return r
    }

    override suspend fun transcribe(pcm: ShortArray, sampleRate: Int, hint: VoiceLang?): SttResult =
        withContext(Dispatchers.Default) {
            lock.withLock {
                val r = ensure()
                val t0 = System.nanoTime()
                val stream = r.createStream()
                try {
                    stream.acceptWaveform(Resample.pcm16ToFloat(pcm), sampleRate)
                    r.decode(stream)
                    val res = r.getResult(stream)
                    val ms = (System.nanoTime() - t0) / 1_000_000
                    SttResult(res.text.trim(), VoiceLang.fromCode(res.lang), ms)
                } finally {
                    stream.release()
                }
            }
        }

    override fun release() {
        recognizer?.release()
        recognizer = null
    }
}

/**
 * TTS sul telefono: Piper (VITS) via sherpa-onnx, una voce per lingua.
 * Ogni voce si carica alla prima frase in quella lingua (~1 s) e resta in
 * memoria. Piper sintetizza la frase intera e la consegna in un colpo (la
 * frase la tagliamo noi corta, vedi SentenceSplitter).
 */
class SherpaTextToSpeech(private val packs: VoicePackStore) : TextToSpeech {
    override val name = "piper"
    private val voices = mutableMapOf<VoiceLang, OfflineTts>()
    private val lock = Mutex()

    override fun supports(lang: VoiceLang): Boolean = packs.isInstalled(VoicePacks.tts(lang))

    override suspend fun warmUp(lang: VoiceLang) {
        if (supports(lang)) withContext(Dispatchers.Default) { lock.withLock { voice(lang) } }
    }

    private fun voice(lang: VoiceLang): OfflineTts = voices.getOrPut(lang) {
        val dir = packs.dirOf(VoicePacks.tts(lang))
        val model = dir.listFiles { f -> f.name.endsWith(".onnx") }?.firstOrNull()
            ?: error("nessun .onnx in ${dir.name}")
        val t0 = System.nanoTime()
        OfflineTts(
            config = OfflineTtsConfig(
                model = OfflineTtsModelConfig(
                    vits = OfflineTtsVitsModelConfig(
                        model = model.path,
                        tokens = File(dir, "tokens.txt").path,
                        dataDir = File(dir, "espeak-ng-data").path,
                    ),
                    numThreads = 2,
                ),
            ),
        ).also { Log.i(TAG, "MISURA offline caricamento Piper ${lang.code}=${(System.nanoTime() - t0) / 1_000_000} ms") }
    }

    override fun synthesize(text: String, lang: VoiceLang): Flow<TtsChunk> = callbackFlow {
        lock.withLock {
            val tts = voice(lang)
            val rate = tts.sampleRate()
            val scope = this
            tts.generateWithCallback(text, sid = 0, speed = 1.0f, callback = PiperCallback { samples ->
                if (samples.isNotEmpty()) scope.trySend(TtsChunk(Resample.floatToPcm16(samples), rate))
                // 0 = interrompi: barge-in o turno annullato mentre Piper lavora
                scope.isActive
            })
        }
        close()
        awaitClose()
    }.flowOn(Dispatchers.Default)

    override fun release() {
        voices.values.forEach { runCatching { it.release() } }
        voices.clear()
    }
}

/**
 * Il callback di Piper come CLASSE vera, non come lambda: il JNI di sherpa-onnx
 * cerca per nome il metodo `invoke([F)Ljava/lang/Integer;`, e una lambda Kotlin
 * 2.x compilata con invokedynamic espone solo `invoke(Object)Object` → crash
 * «JNI DETECTED ERROR … NoSuchMethodError» alla prima frase (visto
 * sull'emulatore il 06/10). Una classe che implementa `(FloatArray) -> Int`
 * genera proprio quella firma (ritorno boxed perché è un override generico).
 */
private class PiperCallback(private val onSamples: (FloatArray) -> Boolean) : (FloatArray) -> Int {
    override fun invoke(samples: FloatArray): Int = if (onSamples(samples)) 1 else 0
}

/**
 * Parola di attivazione ([WakeWordConfig]) con il KWS di sherpa-onnx (zipformer da 3,3 M parametri, inglese,
 * parole chiave a vocabolario aperto). Gira a frame da 32 ms; il modello è
 * piccolo (~5 MB in memoria) ma il microfono resta aperto: costa batteria.
 */
class SherpaWakeWord(private val packs: VoicePackStore, private val keywords: () -> String) : WakeWord {
    private var kws: KeywordSpotter? = null
    private var stream: OnlineStream? = null
    /** Le parole chiave con cui è stato costruito [kws]: se la scelta cambia, si ricostruisce (senza riscaricare nulla). */
    private var builtFor: String? = null

    override fun isAvailable(): Boolean = packs.isInstalled(VoicePacks.KWS_WAKE_WORD)

    private fun ensure(): Pair<KeywordSpotter, OnlineStream> {
        val wanted = keywords()
        val k = kws
        val s = stream
        if (k != null && s != null && wanted == builtFor) return k to s
        release()
        val dir = packs.dirOf(VoicePacks.KWS_WAKE_WORD)
        val keywordsFile = File(dir, "keywords.txt").apply { writeText(wanted + "\n") }
        val spotter = KeywordSpotter(
            config = KeywordSpotterConfig(
                featConfig = FeatureConfig(sampleRate = 16_000, featureDim = 80),
                modelConfig = OnlineModelConfig(
                    transducer = OnlineTransducerModelConfig(
                        encoder = File(dir, "encoder-epoch-12-avg-2-chunk-16-left-64.int8.onnx").path,
                        decoder = File(dir, "decoder-epoch-12-avg-2-chunk-16-left-64.onnx").path,
                        joiner = File(dir, "joiner-epoch-12-avg-2-chunk-16-left-64.int8.onnx").path,
                    ),
                    tokens = File(dir, "tokens.txt").path,
                    numThreads = 1,
                    modelType = "zipformer2",
                ),
                keywordsFile = keywordsFile.path,
            ),
        )
        val st = spotter.createStream()
        kws = spotter
        stream = st
        builtFor = wanted
        return spotter to st
    }

    override fun accept(frame: ShortArray): Boolean {
        val (k, s) = ensure()
        s.acceptWaveform(Resample.pcm16ToFloat(frame), 16_000)
        while (k.isReady(s)) {
            k.decode(s)
            val r = k.getResult(s)
            if (r.keyword.isNotBlank()) {
                k.reset(s)
                Log.i(TAG, "parola di attivazione: ${r.keyword}")
                return true
            }
        }
        return false
    }

    override fun reset() {
        val k = kws ?: return
        stream?.let { k.reset(it) }
    }

    override fun release() {
        stream?.release()
        kws?.release()
        stream = null
        kws = null
        builtFor = null
    }
}
