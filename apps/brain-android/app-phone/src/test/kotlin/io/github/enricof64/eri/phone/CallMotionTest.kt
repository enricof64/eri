// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.phone

import io.github.enricof64.eri.phone.domain.CallOrigin
import io.github.enricof64.eri.phone.domain.RingPulse
import io.github.enricof64.eri.phone.domain.SwipeAnswer
import kotlin.test.AfterTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** p2.8 (SPEC §189.30): the motion rules of the call screens. */
class CallMotionTest {
    @AfterTest fun reset() = CallOrigin.clear()

    @Test fun theRingPulsesTwiceThenRests() {
        assertEquals(0f, RingPulse.at(0), 1e-3f)
        assertTrue(RingPulse.at(200) > 0.95f)          // first «drin»
        assertEquals(0f, RingPulse.at(450))             // the gap
        assertTrue(RingPulse.at(720) > 0.95f)           // second «drin»
        assertEquals(0f, RingPulse.at(1_500))           // the pause
        assertEquals(RingPulse.at(200), RingPulse.at(200 + RingPulse.CYCLE_MS), 1e-4f)
        (0L..4_000L step 37).forEach { assertTrue(RingPulse.at(it) in 0f..1f) }
    }

    @Test fun swipeFiresOnlyPastTheThresholdAndTicksOnce() {
        assertEquals(SwipeAnswer.Outcome.NONE, SwipeAnswer.outcome(0.59f))
        assertEquals(SwipeAnswer.Outcome.ANSWER, SwipeAnswer.outcome(0.6f))
        assertEquals(SwipeAnswer.Outcome.DECLINE, SwipeAnswer.outcome(-0.9f))
        assertTrue(SwipeAnswer.crossed(0.5f, 0.65f))
        assertFalse(SwipeAnswer.crossed(0.65f, 0.9f))
        assertTrue(SwipeAnswer.crossed(0.7f, 0.2f))
        assertEquals(1f, SwipeAnswer.fraction(500f, 100f))
        assertEquals(0f, SwipeAnswer.fraction(10f, 0f))
        assertEquals(1f, SwipeAnswer.tint(-0.8f))
    }

    @Test fun theCallScreenGrowsOutOfThePlaceTheCallStartedFrom() {
        CallOrigin.record(CallOrigin.KEYPAD, CallOrigin.Kind.BUTTON, 540f, 2_000f, 230f)
        CallOrigin.record("Anna Example", CallOrigin.Kind.AVATAR, 100f, 600f, 115f)
        CallOrigin.arm(CallOrigin.KEYPAD, now = 1_000)
        val m = CallOrigin.take(now = 1_500)
        assertEquals(CallOrigin.Kind.BUTTON, m?.kind)
        assertNull(CallOrigin.take(now = 1_600))                    // once
        assertEquals(230f / 660f, CallOrigin.startScale(m, 660f), 1e-4f)
        CallOrigin.arm("Anna Example", now = 0)
        assertNull(CallOrigin.take(now = CallOrigin.TTL_MS + 1))    // stale
        CallOrigin.arm("Nobody", now = 0)
        assertNull(CallOrigin.take(now = 1))                        // never seen: plain entry
        assertEquals(1f, CallOrigin.startScale(null, 660f))
    }
}
