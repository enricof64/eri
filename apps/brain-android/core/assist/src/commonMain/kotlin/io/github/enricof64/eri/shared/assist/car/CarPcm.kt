// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.assist.car

import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.flow
import kotlinx.coroutines.isActive

/**
 * A PCM16 recorder seen as three calls: the car's CarAudioRecord on Android,
 * a fake in tests. [read] returns the bytes read, or a negative code when the
 * host closed the microphone.
 */
interface PcmRecorder {
    fun start()
    fun read(buffer: ByteArray, offset: Int, length: Int): Int
    fun stop()
}

/** The host took the car microphone back (Android Auto disconnected, another app recording). */
class CarMicClosed(val code: Int) : Exception("microfono dell'auto chiuso dall'host ($code)")

/**
 * The car microphone as the voice session's frames: [open] a recorder, read
 * [chunkBytes] at a time, cut into [frameSamples] frames ([PcmFramer]); the
 * recorder is always stopped, also when the collector is cancelled. Pure, so
 * the adapter around CarAudioRecord is tested with a fake ([PcmRecorder]).
 */
fun carPcmFrames(open: () -> PcmRecorder, chunkBytes: Int, frameSamples: Int, log: (String) -> Unit = {}): Flow<ShortArray> = flow {
    val rec = open()
    val framer = PcmFramer(frameSamples)
    val chunk = ByteArray(chunkBytes)
    rec.start()
    log("microfono dell'auto aperto")
    try {
        while (currentCoroutineContext().isActive) {
            val n = rec.read(chunk, 0, chunk.size)
            if (n < 0) throw CarMicClosed(n)
            for (f in framer.push(chunk, n)) emit(f)
        }
    } finally {
        runCatching { rec.stop() }
        log("microfono dell'auto chiuso")
    }
}
