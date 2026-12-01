// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.assist.voice

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.async
import kotlinx.coroutines.delay
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeoutOrNull
import kotlin.math.PI
import kotlin.math.sin
import kotlin.test.Test
import kotlin.test.assertNotNull
import kotlin.test.assertTrue

/**
 * Plays a tone through the real engine: no microphone permission needed. It
 * guards the part that can hang the whole voice session (stop() from the
 * session thread while buffers are pending). Returns early, without failing,
 * when the machine gives no audio session or output (a CI host).
 */
class IosPlaybackTest {
    private fun tone(ms: Int, rate: Int = 24_000): ByteArray {
        val n = rate * ms / 1000
        val out = ByteArray(n * 2)
        for (i in 0 until n) {
            val v = (sin(2 * PI * 440 * i / rate) * 8000).toInt()
            out[2 * i] = (v and 0xFF).toByte(); out[2 * i + 1] = ((v shr 8) and 0xFF).toByte()
        }
        return out
    }

    private fun playbackOrNull(): Pair<io.github.enricof64.eri.shared.assist.voice.AudioPlayback, () -> Unit>? {
        val kit = IosVoiceAudio().kit()
        return try {
            kit.playback.start(24_000)
            kit.playback to { kit.release() }
        } catch (t: Throwable) { kit.release(); null }
    }

    @Test fun drainReturnsAndStopFromAnotherThreadDoesNotHang() = runBlocking {
        val (p, done) = playbackOrNull() ?: return@runBlocking
        try {
            p.write(tone(700))
            p.drain()   // bounded by its own deadline; must come back
            val played = p.playedMs()
            // best effort: with no output device nothing is played and the position stays 0
            assertTrue(played == null || played in 0..1_500, "playedMs=$played")

            p.start(24_000)
            p.write(tone(1500))
            delay(200)
            val stopped = async(Dispatchers.Default) { p.stop(); p.level() }
            assertNotNull(withTimeoutOrNull(3_000) { stopped.await() }, "stop() hung")
            p.start(24_000)
            p.write(tone(100))
            val drained = async(Dispatchers.Default) { p.drain() }
            assertNotNull(withTimeoutOrNull(5_000) { drained.await() }, "drain() hung after stop")
        } finally {
            val rel = async(Dispatchers.Default) { done() }
            assertNotNull(withTimeoutOrNull(3_000) { rel.await() }, "release() hung")
        }
    }
}
