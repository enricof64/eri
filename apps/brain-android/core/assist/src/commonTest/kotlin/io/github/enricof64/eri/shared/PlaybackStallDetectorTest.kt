// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.assist.voice.PlaybackStallDetector
import kotlin.test.Test
import kotlin.test.assertFalse
import kotlin.test.assertTrue

class PlaybackStallDetectorTest {
    @Test fun aMovingHeadIsNeverAStall() {
        val d = PlaybackStallDetector(1_000)
        for (i in 0..20) assertFalse(d.stalled(i * 200L, i * 4_800L, 10_000, true))
    }

    @Test fun aFrozenHeadWithAudioWaitingIsReportedOnce() {
        val d = PlaybackStallDetector(1_000)
        assertFalse(d.stalled(0, 100, 10_000, true))
        assertFalse(d.stalled(900, 100, 10_000, true))
        assertTrue(d.stalled(1_000, 100, 10_000, true))
        assertFalse(d.stalled(5_000, 100, 10_000, true))
    }

    @Test fun nothingBufferedOrNotPlayingIsNotAStall() {
        val d = PlaybackStallDetector(1_000)
        assertFalse(d.stalled(0, 100, 0, true))
        assertFalse(d.stalled(5_000, 100, 0, true))
        assertFalse(d.stalled(0, 100, 10_000, false))
        assertFalse(d.stalled(5_000, 100, 10_000, false))
    }

    @Test fun resetArmsItAgain() {
        val d = PlaybackStallDetector(1_000)
        d.stalled(0, 5, 100, true)
        assertTrue(d.stalled(1_500, 5, 100, true))
        d.reset()
        d.stalled(2_000, 5, 100, true)
        assertTrue(d.stalled(3_100, 5, 100, true))
    }
}
