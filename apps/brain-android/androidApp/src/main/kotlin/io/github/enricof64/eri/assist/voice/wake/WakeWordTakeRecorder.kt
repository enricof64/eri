// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.assist.voice.wake

import android.annotation.SuppressLint
import android.media.AudioFormat
import android.media.AudioRecord
import android.media.MediaRecorder
import kotlin.math.abs
import kotlin.math.sqrt

/** One recorded take of the wake phrase: 16 kHz mono PCM and what the quality check needs. Never leaves memory. */
class WakeTake(val pcm: ShortArray, val voicedMs: Int, val clipFraction: Float)

/**
 * Records one take: opens the microphone, waits for the voice, stops after a second of silence (or at the
 * limit). Plain energy detection: it only decides when to stop and how long the person spoke, the quality
 * verdict is `WakeSampleQuality`. The audio stays in memory for the offline analysis and is dropped after.
 */
object WakeWordTakeRecorder {
    private const val RATE = 16_000
    private const val FRAME = 512 // 32 ms, same as the wake-word service
    private const val MAX_MS = 6_000
    private const val SILENCE_END_MS = 1_000
    private const val WAIT_FOR_VOICE_MS = 5_000

    /** Blocking: call from a background dispatcher. Null = the microphone is not available. */
    @SuppressLint("MissingPermission") // the screen asks for it first
    fun record(): WakeTake? {
        val min = AudioRecord.getMinBufferSize(RATE, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT)
        val rec = AudioRecord(MediaRecorder.AudioSource.VOICE_RECOGNITION, RATE, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT, maxOf(min, FRAME * 16))
        if (rec.state != AudioRecord.STATE_INITIALIZED) { rec.release(); return null }
        val all = ArrayList<ShortArray>()
        var noise = 0.0
        var voiced = 0
        var started = false
        var silentMs = 0
        var elapsed = 0
        var clipped = 0L
        var total = 0L
        try {
            rec.startRecording()
            while (elapsed < MAX_MS + WAIT_FOR_VOICE_MS) {
                val f = ShortArray(FRAME)
                var off = 0
                while (off < FRAME) {
                    val n = rec.read(f, off, FRAME - off)
                    if (n < 0) return null
                    off += n
                }
                all.add(f)
                elapsed += FRAME * 1000 / RATE
                val rms = rms(f)
                if (!started) {
                    // the first frames set the room's noise level
                    noise = if (all.size <= 8) maxOf(noise, rms) else noise
                }
                val isVoice = rms > maxOf(noise * 3.0, 400.0) && all.size > 8
                if (isVoice) {
                    started = true; voiced++; silentMs = 0
                    f.forEach { if (abs(it.toInt()) >= 32_000) clipped++ }
                    total += f.size
                } else if (started) {
                    silentMs += FRAME * 1000 / RATE
                    total += f.size
                    if (silentMs >= SILENCE_END_MS) break
                }
                if (!started && elapsed >= WAIT_FOR_VOICE_MS) break
                if (started && voiced * FRAME * 1000 / RATE >= MAX_MS) break
            }
        } finally {
            runCatching { rec.stop() }
            rec.release()
        }
        val pcm = ShortArray(all.size * FRAME)
        all.forEachIndexed { i, f -> f.copyInto(pcm, i * FRAME) }
        return WakeTake(pcm, voiced * FRAME * 1000 / RATE, if (total == 0L) 0f else clipped.toFloat() / total)
    }

    private fun rms(f: ShortArray): Double {
        var s = 0.0
        for (x in f) s += x.toDouble() * x
        return sqrt(s / f.size)
    }
}
