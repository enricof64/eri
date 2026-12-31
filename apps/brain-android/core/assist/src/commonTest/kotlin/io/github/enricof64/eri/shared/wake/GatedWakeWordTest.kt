// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared.wake

import io.github.enricof64.eri.shared.assist.voice.offline.EnergyVad
import io.github.enricof64.eri.shared.assist.voice.offline.GatedWakeWord
import io.github.enricof64.eri.shared.assist.voice.offline.PocketDebounce
import io.github.enricof64.eri.shared.assist.voice.offline.WakePausePolicy
import io.github.enricof64.eri.shared.assist.voice.offline.WakeWord
import kotlin.random.Random
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue
import kotlin.time.TimeSource

/** Frame of 512 samples (32 ms) at a constant RMS [amp], with a little noise on top. */
private fun frame(amp: Int, rnd: Random): ShortArray =
    ShortArray(512) { i -> ((if (i % 2 == 0) amp else -amp) + rnd.nextInt(-3, 4)).toShort() }

private fun ampOf(f: ShortArray): Int = f.maxOf { kotlin.math.abs(it.toInt()) }.let { (it / 10) * 10 } // coarse bucket

/**
 * Stands in for the real keyword model: fires when the frames received since its last reset END with the
 * keyword's amplitude pattern, so a clipped onset (or a missing reset) means no detection.
 */
private class FakeKws(private val pattern: List<Int>) : WakeWord {
    val seen = ArrayList<Int>()
    var received = 0L
    override fun isAvailable() = true
    override fun accept(frame: ShortArray): Boolean {
        received++
        seen += ampOf(frame)
        return seen.size >= pattern.size && seen.takeLast(pattern.size) == pattern
    }
    override fun reset() { seen.clear() }
}

class GatedWakeWordTest {
    private val rnd = Random(7)
    private val quiet = 10      // room noise
    /** A keyword with a SOFT onset: two frames below the speech threshold, then the loud body (~1 s). */
    private val keyword = listOf(20, 20) + List(30) { 400 + (it % 3) * 100 }

    private fun feed(g: GatedWakeWord, amps: List<Int>): Boolean {
        var hit = false
        for (a in amps) if (g.accept(frame(a, rnd))) hit = true
        return hit
    }

    private fun silence(frames: Int) = List(frames) { quiet }

    @Test fun keywordWithSoftOnsetIsStillDetectedBecauseOfThePreRoll() {
        val g = GatedWakeWord(FakeKws(keyword))
        assertTrue(feed(g, silence(300) + keyword + silence(10)))
    }

    @Test fun withoutPreRollTheSoftOnsetIsClipped() {
        val g = GatedWakeWord(FakeKws(keyword), preRollMs = 0)
        assertFalse(feed(g, silence(300) + keyword + silence(10)), "the control: no pre-roll must lose the onset, or the test proves nothing")
    }

    @Test fun detectionAfterSpeechAndLongSilenceAndRepeatedly() {
        val g = GatedWakeWord(FakeKws(keyword))
        val chatter = List(40) { 300 + (it % 5) * 80 }
        assertFalse(feed(g, silence(100) + chatter + silence(100)))
        assertTrue(feed(g, keyword))
        assertTrue(feed(g, silence(200) + keyword))
        assertTrue(feed(g, silence(50) + keyword))
    }

    @Test fun keywordRightAfterOtherSpeechInsideTheHangover() {
        val g = GatedWakeWord(FakeKws(keyword))
        assertTrue(feed(g, silence(50) + List(10) { 500 } + silence(5) + keyword))
    }

    /**
     * Frames the model sees, per scenario, with and without the gate, plus the gate's own cost. The real model's
     * CPU per frame is NOT measurable here (native onnxruntime); see the PR for how to measure it on the phone.
     */
    @Test fun benchmarkFramesFedToTheModel() {
        val framesPerMin = 1875 // 60 s / 32 ms
        val scenarios = linkedMapOf(
            "quiet room (noise only)" to List(framesPerMin * 10) { quiet },
            "TV-like speech 20% of the time" to List(framesPerMin * 10) { i -> if ((i / 600) % 5 == 0) 300 + (i % 7) * 60 else quiet },
            "continuous speech with short pauses" to List(framesPerMin * 10) { if (it % 25 < 3) quiet else 300 + (it % 7) * 60 },
        )
        for ((name, amps) in scenarios) {
            val g = GatedWakeWord(FakeKws(keyword))
            val frames = amps.map { frame(it, rnd) }
            val t0 = TimeSource.Monotonic.markNow()
            for (f in frames) g.accept(f)
            val ns = t0.elapsedNow().inWholeNanoseconds
            val fed = 100.0 * g.framesFed / g.framesIn
            println("BENCH $name: fed ${g.framesFed}/${g.framesIn} frames (${kotlin.math.round(fed * 10) / 10}%), gate cost ${ns / g.framesIn} ns/frame on the JVM")
            if (name.startsWith("quiet")) assertTrue(fed < 2.0, "quiet room must almost never reach the model: $fed%")
            if (name.startsWith("continuous")) assertTrue(fed > 90.0, "continuous speech must reach the model: $fed%")
            if (name.startsWith("TV")) assertTrue(fed < 40.0, "20% speech should feed well under half: $fed%")
        }
    }

    @Test fun vadFollowsAChangingNoiseFloor() {
        val vad = EnergyVad()
        repeat(100) { assertFalse(vad.isSpeech(frame(10, rnd))) }
        assertTrue(vad.isSpeech(frame(400, rnd)))
        repeat(1500) { vad.isSpeech(frame(100, rnd)) } // a noisier room: becomes the new floor
        assertFalse(vad.isSpeech(frame(100, rnd)))
        assertTrue(vad.isSpeech(frame(900, rnd)))
    }

    @Test fun pausePolicy() {
        assertTrue(WakePausePolicy.shouldPause(inCall = true, otherRecording = false))
        assertTrue(WakePausePolicy.shouldPause(inCall = false, otherRecording = true))
        assertFalse(WakePausePolicy.shouldPause(inCall = false, otherRecording = false))
        assertEquals(false, WakePausePolicy.shouldPause(false, false))
    }

    @Test fun pocketPauseIsOffByDefaultAndNeedsTheSetting() {
        assertFalse(WakePausePolicy.shouldPause(false, false, pocketPauseEnabled = false, pocketCovered = true))
        assertTrue(WakePausePolicy.shouldPause(false, false, pocketPauseEnabled = true, pocketCovered = true))
        assertFalse(WakePausePolicy.shouldPause(false, false, pocketPauseEnabled = true, pocketCovered = false))
        assertTrue(WakePausePolicy.shouldPause(true, false, pocketPauseEnabled = false, pocketCovered = false))
    }

    @Test fun pocketDebounceEntersAfterTwoSecondsAndLeavesAtOnce() {
        val d = PocketDebounce(2_000)
        assertFalse(d.update(0, screenOff = true, proximityCovered = true))
        assertFalse(d.update(1_900, screenOff = true, proximityCovered = true))
        assertTrue(d.update(2_000, screenOff = true, proximityCovered = true))
        assertTrue(d.update(9_000, screenOff = true, proximityCovered = true))
        assertFalse(d.update(9_100, screenOff = false, proximityCovered = true)) // screen on: out at once
        assertFalse(d.update(9_200, screenOff = true, proximityCovered = false)) // sensor free: out at once
    }

    @Test fun pocketDebounceIgnoresBriefCoverAndMissingSensor() {
        val d = PocketDebounce(2_000)
        d.update(0, true, true)
        d.update(1_500, true, false) // a hand brushed the sensor: timer restarts
        assertFalse(d.update(3_000, true, true))
        assertTrue(d.update(5_000, true, true))
        val none = PocketDebounce(2_000) // no sensor => never covered => never paused
        repeat(10) { assertFalse(none.update(it * 5_000L, true, false)) }
    }
}
