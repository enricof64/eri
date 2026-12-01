// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.data

import android.media.MediaCodec
import android.media.MediaExtractor
import android.media.MediaFormat
import java.io.ByteArrayOutputStream
import java.io.File
import java.nio.ByteBuffer
import java.nio.ByteOrder
import kotlin.math.sqrt
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

/**
 * A REAL amplitude waveform for the voice-note bubble (restyle stage 3, DESIGN.md §3: "28 bars
 * driven by actual audio amplitude data"). Neither [io.github.enricof64.eri.messaggi.data.
 * VoiceRecorder] nor the bridge's own `m.audio` event carries amplitude data of its own — this
 * decodes the already-downloaded OGG/Opus file ([MediaFileCache.fileFor]'s own output) straight
 * to PCM via [MediaExtractor]/[MediaCodec] (both are on-device, no extra library) and reduces it
 * to [BAR_COUNT] RMS buckets. Per the restyle brief: if decoding genuinely fails for a file, the
 * caller falls back to the old flat bar — a wrong-but-plausible-looking waveform would be worse
 * than that (it would look informative while lying), so this returns `null`, never a guess.
 */
object WaveformExtractor {
    const val BAR_COUNT = 28

    /** `null` for anything [decode] cannot handle (an audio track `MediaExtractor` doesn't find
     * in the container, a codec it cannot instantiate, a corrupt file, …) — never throws. Runs on
     * [Dispatchers.Default]: this is CPU-bound decode work, not I/O (the file is already local),
     * and callers (a Composable's `LaunchedEffect`) must not block the main thread with it. */
    suspend fun extract(file: File): FloatArray? = withContext(Dispatchers.Default) {
        runCatching { decode(file) }.getOrNull()
    }

    private fun decode(file: File): FloatArray? {
        val extractor = MediaExtractor()
        try {
            extractor.setDataSource(file.absolutePath)
            var trackIndex = -1
            var format: MediaFormat? = null
            for (i in 0 until extractor.trackCount) {
                val candidate = extractor.getTrackFormat(i)
                if (candidate.getString(MediaFormat.KEY_MIME)?.startsWith("audio/") == true) {
                    trackIndex = i
                    format = candidate
                    break
                }
            }
            if (trackIndex < 0 || format == null) return null
            extractor.selectTrack(trackIndex)
            val mime = format.getString(MediaFormat.KEY_MIME) ?: return null
            val codec = MediaCodec.createDecoderByType(mime)
            return try {
                codec.configure(format, null, null, 0)
                codec.start()
                val pcm = decodeToPcm(extractor, codec)
                if (pcm.isEmpty()) null else bucketize(pcm, BAR_COUNT)
            } finally {
                runCatching { codec.stop() }
                runCatching { codec.release() }
            }
        } finally {
            runCatching { extractor.release() }
        }
    }

    /** Drains [extractor] fully through [codec] into raw PCM bytes — plain synchronous
     * buffer-queue polling (no `MediaCodec.Callback`/async mode needed: this already runs off
     * the main thread, see [extract]). [MAX_ITERATIONS] is a safety net, not an expected path: a
     * well-formed file reaches end-of-stream in at most a few thousand loop turns for a typical
     * voice note; a corrupt one that never signals EOS would otherwise spin forever instead of
     * just falling back to the flat bar. */
    private fun decodeToPcm(extractor: MediaExtractor, codec: MediaCodec): ByteArray {
        val out = ByteArrayOutputStream()
        val info = MediaCodec.BufferInfo()
        var inputDone = false
        var outputDone = false
        var iterations = 0
        while (!outputDone && iterations++ < MAX_ITERATIONS) {
            if (!inputDone) {
                val inputIndex = codec.dequeueInputBuffer(TIMEOUT_US)
                if (inputIndex >= 0) {
                    val inputBuffer = codec.getInputBuffer(inputIndex)
                    val sampleSize = if (inputBuffer != null) extractor.readSampleData(inputBuffer, 0) else -1
                    if (sampleSize < 0) {
                        codec.queueInputBuffer(inputIndex, 0, 0, 0, MediaCodec.BUFFER_FLAG_END_OF_STREAM)
                        inputDone = true
                    } else {
                        codec.queueInputBuffer(inputIndex, 0, sampleSize, extractor.sampleTime, 0)
                        extractor.advance()
                    }
                }
            }
            val outputIndex = codec.dequeueOutputBuffer(info, TIMEOUT_US)
            if (outputIndex >= 0) {
                if (info.size > 0) {
                    val outputBuffer = codec.getOutputBuffer(outputIndex)
                    if (outputBuffer != null) {
                        val chunk = ByteArray(info.size)
                        outputBuffer.position(info.offset)
                        outputBuffer.get(chunk)
                        out.write(chunk)
                    }
                }
                codec.releaseOutputBuffer(outputIndex, false)
                if (info.flags and MediaCodec.BUFFER_FLAG_END_OF_STREAM != 0) outputDone = true
            }
        }
        return out.toByteArray()
    }

    private const val TIMEOUT_US = 10_000L
    private const val MAX_ITERATIONS = 200_000
}

/** Reduces 16-bit PCM [pcm] to [barCount] normalized RMS amplitude buckets in `0.05f..1f` (a
 * small floor so a near-silent stretch still draws a visible sliver, same convention every other
 * chat app's waveform uses — a true `0f` bar reads as "broken", not "quiet"). Plain JVM code (no
 * `android.*` import) on purpose: this module has no Robolectric (see the README), so this is the
 * one piece of [WaveformExtractor] a unit test can actually exercise — [WaveformExtractor.decode]
 * itself needs a real `MediaExtractor`/`MediaCodec` and is therefore only exercised on-device.
 * Ignores channel-count/interleaving: for a bar chart's purpose (not audio processing), treating
 * interleaved stereo samples as one amplitude stream is indistinguishable from a careful per-
 * channel mix-down, at a fraction of the complexity. */
internal fun bucketize(pcm: ByteArray, barCount: Int): FloatArray {
    val sampleCount = pcm.size / 2
    if (sampleCount <= 0 || barCount <= 0) return FloatArray(barCount.coerceAtLeast(0))
    val buffer = ByteBuffer.wrap(pcm).order(ByteOrder.LITTLE_ENDIAN)
    val samplesPerBucket = (sampleCount.toDouble() / barCount)
    val result = FloatArray(barCount)
    for (bucket in 0 until barCount) {
        val start = (bucket * samplesPerBucket).toInt()
        val end = (((bucket + 1) * samplesPerBucket).toInt()).coerceAtMost(sampleCount)
        if (start >= end) continue
        var sumSquares = 0.0
        for (i in start until end) {
            val sample = buffer.getShort(i * 2).toDouble() / Short.MAX_VALUE
            sumSquares += sample * sample
        }
        result[bucket] = sqrt(sumSquares / (end - start)).toFloat()
    }
    val max = result.maxOrNull()?.takeIf { it > 0.001f } ?: 1f
    for (i in result.indices) result[i] = (result[i] / max).coerceIn(0.05f, 1f)
    return result
}
