// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi

import io.github.enricof64.eri.messaggi.data.bucketize
import java.nio.ByteBuffer
import java.nio.ByteOrder
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

/**
 * [bucketize] (restyle stage 3: real voice-note waveform, DESIGN.md §3 "28 bars driven by actual
 * audio amplitude data") is the one piece of [io.github.enricof64.eri.messaggi.data.
 * WaveformExtractor] pure enough to run as a plain JVM test — the actual
 * `MediaExtractor`/`MediaCodec` decode needs a real Android runtime (this module has no
 * Robolectric, see the README) and is only exercised on-device.
 */
class WaveformExtractorTest {
    private fun pcmOf(samples: List<Short>): ByteArray {
        val buffer = ByteBuffer.allocate(samples.size * 2).order(ByteOrder.LITTLE_ENDIAN)
        samples.forEach { buffer.putShort(it) }
        return buffer.array()
    }

    @Test fun silentAudioBucketsAllSitAtTheVisibleFloor() {
        val pcm = pcmOf(List(280) { 0 })
        val bars = bucketize(pcm, 28)
        assertEquals(28, bars.size)
        // Every bucket is true silence, so the max-normalization has nothing to scale against —
        // each one lands on the floor rather than a true 0f (see the function's own doc: a flat
        // "0" bar reads as broken, not quiet).
        bars.forEach { assertEquals(0.05f, it) }
    }

    @Test fun oneLoudBucketStandsOutAgainstQuietOnes() {
        val loud = List(10) { Short.MAX_VALUE }
        val quiet = List(10) { 0.toShort() }
        // 28 buckets of 10 samples each: bucket 5 is loud, every other one silent.
        val samples = (0 until 28).flatMap { if (it == 5) loud else quiet }
        val bars = bucketize(pcmOf(samples), 28)
        assertEquals(1.0f, bars[5])
        bars.forEachIndexed { index, value -> if (index != 5) assertEquals(0.05f, value) }
    }

    @Test fun amplitudeOrderingIsPreservedAcrossBuckets() {
        // Bucket 0 quiet, bucket 1 medium, bucket 2 loud — the RMS ordering must match.
        val quiet = List(100) { (if (it % 2 == 0) 500 else -500).toShort() }
        val medium = List(100) { (if (it % 2 == 0) 8000 else -8000).toShort() }
        val loud = List(100) { (if (it % 2 == 0) Short.MAX_VALUE else (Short.MIN_VALUE + 1).toShort()) }
        val bars = bucketize(pcmOf(quiet + medium + loud), 3)
        assertTrue(bars[0] < bars[1])
        assertTrue(bars[1] < bars[2])
        assertEquals(1.0f, bars[2])
    }

    @Test fun emptyPcmYieldsAllZeroBars() {
        val bars = bucketize(ByteArray(0), 28)
        assertEquals(28, bars.size)
        bars.forEach { assertEquals(0f, it) }
    }

    @Test fun zeroBarCountYieldsAnEmptyArray() {
        assertEquals(0, bucketize(pcmOf(listOf(1, 2, 3)), 0).size)
    }
}
