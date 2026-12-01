// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi

import io.github.enricof64.eri.messaggi.ui.nextPlaybackSpeed
import io.github.enricof64.eri.messaggi.ui.speedLabel
import kotlin.test.Test
import kotlin.test.assertEquals

/**
 * [AudioPlaybackController][io.github.enricof64.eri.messaggi.ui.AudioPlaybackController] itself
 * needs a real [android.media.MediaPlayer] and isn't worth a Robolectric dependency just for
 * this — so the speed-cycling decision is pulled out as a pure function over a plain [Float] and
 * tested directly here, same split [ProximityRoutingTest] already uses for the proximity router.
 */
class AudioPlaybackControllerTest {

    // --- nextPlaybackSpeed: 1x -> 1.5x -> 2x -> 1x ---

    @Test fun oneXAdvancesToOnePointFiveX() {
        assertEquals(1.5f, nextPlaybackSpeed(1.0f))
    }

    @Test fun onePointFiveXAdvancesToTwoX() {
        assertEquals(2.0f, nextPlaybackSpeed(1.5f))
    }

    @Test fun twoXWrapsBackToOneX() {
        assertEquals(1.0f, nextPlaybackSpeed(2.0f))
    }

    @Test fun anUnrecognisedSpeedFallsBackToOneXRatherThanGettingStuck() {
        assertEquals(1.0f, nextPlaybackSpeed(3.0f))
    }

    // --- speedLabel ---

    @Test fun oneXLabel() {
        assertEquals("1×", speedLabel(1.0f))
    }

    @Test fun onePointFiveXLabel() {
        assertEquals("1.5×", speedLabel(1.5f))
    }

    @Test fun twoXLabel() {
        assertEquals("2×", speedLabel(2.0f))
    }

    @Test fun anUnrecognisedSpeedLabelsAsOneXRatherThanShowingAWrongNumber() {
        assertEquals("1×", speedLabel(3.0f))
    }
}
