// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.assist.voice.speaker

import android.os.Debug
import android.util.Log
import com.k2fsa.sherpa.onnx.SpeakerEmbeddingExtractor
import com.k2fsa.sherpa.onnx.SpeakerEmbeddingExtractorConfig
import io.github.enricof64.eri.shared.assist.voice.speaker.SpeakerVerifier
import java.io.File
import java.util.concurrent.atomic.AtomicLong

/** The speaker-embedding model: one file, downloaded on demand (never inside the APK). */
object SpeakerModel {
    /** Stored in every profile: a profile made with another model is not comparable. */
    const val ID = "wespeaker-campplus-voxceleb-v1"
    const val FILE = "wespeaker_en_voxceleb_CAM++.onnx"
    const val URL = "https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-recongition-models/$FILE"
    /** Digest and size as GitHub states them for the asset (the release's checksum.txt is out of date). */
    const val SHA256 = "00eddc01af58afef93d870df1138e41711619b4b7c1c505b48106ee003daa833"
    const val BYTES = 29_281_675L
    const val LICENSE = "CC BY 4.0 (WeSpeaker CAM++, trained on VoxCeleb)" // i18n-ok: licence name
    const val TITLE = "Voice recognition (WeSpeaker CAM++)" // i18n-ok: download notification title
}

/**
 * CAM++ through sherpa-onnx, one thread (battery). It is only called from the gate's
 * worker, never from the audio loop. Numbers go to [report] so the test log carries
 * the phone's real cost (wall and CPU time per window).
 */
class SherpaSpeakerVerifier(private val modelFile: () -> File) : SpeakerVerifier {
    override val modelId: String = SpeakerModel.ID

    @Volatile private var extractor: SpeakerEmbeddingExtractor? = null
    @Volatile private var failed = false

    private val calls = AtomicLong()
    private val wallMicros = AtomicLong()
    private val cpuMicros = AtomicLong()

    /** Receives a line every 10 windows: `speaker: n windows, wall X ms, cpu Y ms per window`. */
    @Volatile var report: ((String) -> Unit)? = null

    override val ready: Boolean get() = !failed && (extractor != null || modelFile().isFile)

    @Synchronized private fun load(): SpeakerEmbeddingExtractor? {
        extractor?.let { return it }
        val f = modelFile()
        if (failed || !f.isFile) return null
        return try {
            SpeakerEmbeddingExtractor(config = SpeakerEmbeddingExtractorConfig(model = f.path, numThreads = 1, debug = false, provider = "cpu"))
                .also { extractor = it }
        } catch (t: Throwable) {
            Log.w(TAG, "speaker model not loaded: ${t.message}")
            failed = true
            null
        }
    }

    override fun embed(pcm: ShortArray): FloatArray? {
        val ex = extractor ?: load() ?: return null
        val wall0 = System.nanoTime()
        val cpu0 = Debug.threadCpuTimeNanos()
        val stream = ex.createStream()
        try {
            stream.acceptWaveform(FloatArray(pcm.size) { pcm[it] / 32768f }, 16_000)
            stream.inputFinished()
            if (!ex.isReady(stream)) return null
            val out = ex.compute(stream)
            val n = calls.incrementAndGet()
            wallMicros.addAndGet((System.nanoTime() - wall0) / 1000)
            cpuMicros.addAndGet((Debug.threadCpuTimeNanos() - cpu0) / 1000)
            if (n % 10 == 0L) {
                report?.invoke("speaker: $n windows, wall ${wallMicros.get() / n / 1000.0} ms, cpu ${cpuMicros.get() / n / 1000.0} ms per window") // i18n-ok: test-log line, not shown
            }
            return out
        } finally {
            stream.release()
        }
    }

    fun release() {
        extractor?.release()
        extractor = null
    }

    private companion object {
        const val TAG = "BrainVoice"
    }
}
