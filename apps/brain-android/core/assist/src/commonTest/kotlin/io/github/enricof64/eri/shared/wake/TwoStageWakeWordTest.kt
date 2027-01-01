// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared.wake

import io.github.enricof64.eri.shared.assist.voice.offline.AudioHistory
import io.github.enricof64.eri.shared.assist.voice.offline.TwoStageWakeWord
import io.github.enricof64.eri.shared.assist.voice.offline.WakeReason
import io.github.enricof64.eri.shared.assist.voice.offline.WakeVerdict
import io.github.enricof64.eri.shared.assist.voice.offline.WakeVerifier
import io.github.enricof64.eri.shared.assist.voice.offline.WakeWord
import kotlin.test.Test
import kotlin.test.assertContentEquals
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

private fun pcm(vararg v: Int) = ShortArray(v.size) { v[it].toShort() }

/** Fires on the frame whose first sample is [hitAt]. */
private class TriggerOn(private val hitAt: Int) : WakeWord {
    var resets = 0
    override fun isAvailable() = true
    override fun accept(frame: ShortArray) = frame[0].toInt() == hitAt
    override fun reset() { resets++ }
}

class AudioHistoryTest {
    @Test fun keepsOnlyTheLatestSamplesOldestFirst() {
        val h = AudioHistory(5)
        h.write(pcm(1, 2, 3))
        assertContentEquals(pcm(1, 2, 3), h.snapshot())
        h.write(pcm(4, 5, 6, 7))
        assertEquals(5, h.size)
        assertContentEquals(pcm(3, 4, 5, 6, 7), h.snapshot())
    }

    @Test fun snapshotOfTheLastNSamples() {
        val h = AudioHistory(4)
        h.write(pcm(1, 2, 3, 4, 5, 6)) // wraps
        assertContentEquals(pcm(5, 6), h.snapshot(2))
        assertContentEquals(pcm(3, 4, 5, 6), h.snapshot(99))
    }

    @Test fun aFrameLargerThanTheRingKeepsItsTail() {
        val h = AudioHistory(3)
        h.write(pcm(1, 2, 3, 4, 5))
        assertContentEquals(pcm(3, 4, 5), h.snapshot())
    }

    @Test fun wrapsAcrossManyWrites() {
        val h = AudioHistory(7)
        var n = 0
        repeat(20) { h.write(ShortArray(3) { (n++).toShort() }) }
        assertContentEquals(ShortArray(7) { (53 + it).toShort() }, h.snapshot())
    }

    @Test fun clearEmptiesIt() {
        val h = AudioHistory(4)
        h.write(pcm(1, 2))
        h.clear()
        assertEquals(0, h.size)
        assertEquals(0, h.snapshot().size)
    }
}

class TwoStageWakeWordTest {
    @Test fun acceptsEveryTriggerAndCountsThem() {
        val two = TwoStageWakeWord(TriggerOn(9))
        assertFalse(two.accept(pcm(1, 1)))
        assertTrue(two.accept(pcm(9, 1)))
        assertTrue(two.accept(pcm(9, 2)))
        assertEquals(2, two.triggers)
        assertEquals(2, two.accepted)
        assertTrue(two.verifyMicrosMax >= 0 && two.verifyMicrosTotal >= two.verifyMicrosMax)
    }

    @Test fun theVerifierSeesTheRecentAudioIncludingTheTriggeringFrame() {
        var seen = ShortArray(0)
        val two = TwoStageWakeWord(TriggerOn(9), { p -> seen = p; WakeVerdict(true, WakeReason.ACCEPTED) }, AudioHistory(6))
        two.accept(pcm(1, 2)); two.accept(pcm(3, 4)); two.accept(pcm(5, 6)); two.accept(pcm(9, 8))
        assertContentEquals(pcm(3, 4, 5, 6, 9, 8), seen)
    }

    @Test fun aRejectedTriggerIsNotReportedAndIsCountedByReason() {
        val verifier = WakeVerifier { WakeVerdict(false, WakeReason.KEYWORD_WEAK) }
        val two = TwoStageWakeWord(TriggerOn(9), verifier)
        assertFalse(two.accept(pcm(9, 0)))
        assertEquals(1, two.triggers)
        assertEquals(0, two.accepted)
        assertEquals(1, two.rejectedCount(WakeReason.KEYWORD_WEAK))
        assertEquals(0, two.rejectedCount(WakeReason.SPEAKER_OTHER))
    }

    @Test fun aThrowingVerifierFailsOpen() {
        val two = TwoStageWakeWord(TriggerOn(9), { error("boom") })
        assertTrue(two.accept(pcm(9, 0)))
        assertEquals(1, two.accepted)
    }

    @Test fun logsCountersAndReasonCodeOnly() {
        val lines = ArrayList<String>()
        val two = TwoStageWakeWord(TriggerOn(7777), log = { lines += it })
        two.accept(pcm(7777, 4242))
        assertEquals(1, lines.size)
        assertTrue("reason=ACCEPTED" in lines[0])
        assertTrue(lines[0].startsWith("wake two-stage: trigger=1 accepted=1 reason=ACCEPTED verify_us="))
    }

    @Test fun resetClearsTheHistoryAndResetsTheInnerDetector() {
        val inner = TriggerOn(9)
        var seen = -1
        val two = TwoStageWakeWord(inner, { p -> seen = p.size; WakeVerdict(true, WakeReason.ACCEPTED) }, AudioHistory(10))
        two.accept(pcm(1, 1, 1))
        two.reset()
        assertEquals(1, inner.resets)
        two.accept(pcm(9, 1))
        assertEquals(2, seen)
    }
}
