// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.assist.voice

// The pure math of the phone's audio ports, kept out of the platform code so it
// is tested without a microphone (iOS: AVAudioEngine, SPEC §211). Nothing here
// knows about a platform: it only moves samples and counts frames.

/** PCM16 little-endian bytes (the TTS frames of the WebSocket, SPEC §1.3) → floats in [-1, 1). */
fun pcm16ToFloat(pcm: ByteArray, length: Int = pcm.size): FloatArray {
    val n = length / 2
    val out = FloatArray(n)
    for (i in 0 until n) {
        val v = ((pcm[2 * i].toInt() and 0xFF) or (pcm[2 * i + 1].toInt() shl 8)).toShort()
        out[i] = v / 32768f
    }
    return out
}

/**
 * Turns the variable-size blocks a platform hands over (an audio tap gives
 * whatever it likes, the buffer size is only a hint) into the exact frames of
 * [AudioCapture.frameSamples] the session expects. The remainder waits for the
 * next block.
 */
class FrameChunker(private val frameSamples: Int = 512) {
    private val pending = ShortArray(frameSamples)
    private var filled = 0

    /** Calls [onFrame] with a NEW array for every complete frame. */
    fun push(samples: ShortArray, count: Int = samples.size, onFrame: (ShortArray) -> Unit) {
        var i = 0
        while (i < count) {
            val take = minOf(frameSamples - filled, count - i)
            samples.copyInto(pending, filled, i, i + take)
            filled += take
            i += take
            if (filled == frameSamples) {
                onFrame(pending.copyOf())
                filled = 0
            }
        }
    }

    /** Samples waiting for the next frame. */
    val buffered: Int get() = filled

    fun reset() { filled = 0 }
}

/**
 * What is playing NOW, from what was queued: one level per 40 ms of audio, tied
 * to its position in the stream, read back with the number of frames really
 * played (the orb pulses with the voice you hear, not with what arrives half a
 * second later). Same windows as Android's `TrackPlayback`.
 */
class OutputLevelTimeline(private val maxWindows: Int = 400) {
    private val windows = ArrayDeque<Pair<Long, Float>>()
    var queuedFrames: Long = 0
        private set

    /** Frames of one 40 ms window at [sampleRate]. */
    private fun window(sampleRate: Int) = maxOf(1, sampleRate / 25)

    fun add(pcm: ShortArray, sampleRate: Int) {
        val win = window(sampleRate)
        var i = 0
        while (i < pcm.size) {
            val end = minOf(pcm.size, i + win)
            windows.addLast((queuedFrames + i) to Pcm.level(pcm, i, end))
            i = end
        }
        queuedFrames += pcm.size
        while (windows.size > maxWindows) windows.removeFirst()
    }

    /** Level 0..1 of the window being played at [playedFrames]; 0 once everything queued has been played. */
    fun level(playedFrames: Long): Float {
        if (playedFrames >= queuedFrames) return 0f
        var lv = 0f
        for ((pos, l) in windows) { if (pos <= playedFrames) lv = l else break }
        return lv
    }

    fun clear() { windows.clear(); queuedFrames = 0 }
}

/**
 * The anti-stutter reserve of the TTS (SPEC §0, Android 06/10): the voice is
 * generated at ~0.6x real time and with a busy CPU it slows down; playing from
 * the first chunk would stutter. Start only with [START_MS] of audio ahead
 * ([RESTART_MS] after an underrun); when the reserve runs out mid-answer, pause
 * and accumulate again. At the end of the answer ([ending]) play what there is.
 */
class PlaybackReserve(private val sampleRate: () -> Int) {
    /** True while the player waits to accumulate again after running dry. */
    var rebuffering: Boolean = false
        private set
    var underruns: Int = 0
        private set

    fun shouldStart(bufferedFrames: Long, ending: Boolean): Boolean {
        if (bufferedFrames <= 0) return false
        val need = sampleRate().toLong() * (if (rebuffering) RESTART_MS else START_MS) / 1000
        return bufferedFrames >= need || ending
    }

    fun onStarted() { rebuffering = false }

    /** Ran dry in the middle of an answer: pause and accumulate again. */
    fun shouldPause(bufferedFrames: Long, ending: Boolean): Boolean {
        val dry = bufferedFrames <= 0 && !ending
        if (dry) { rebuffering = true; underruns++ }
        return dry
    }

    fun reset() { rebuffering = false }

    companion object {
        const val START_MS = 450L
        const val RESTART_MS = 300L
    }
}
