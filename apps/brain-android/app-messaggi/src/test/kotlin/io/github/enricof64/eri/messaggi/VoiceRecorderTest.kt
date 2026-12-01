// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi

import io.github.enricof64.eri.messaggi.data.ActiveTimeAccumulator
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/**
 * [ActiveTimeAccumulator] (feature request, Part A/B4: the live recording timer + mid-recording
 * pause/resume) is the one piece of [io.github.enricof64.eri.messaggi.data.VoiceRecorder]'s
 * pause/resume bookkeeping a plain JVM unit test can exercise — [VoiceRecorder] itself cannot be
 * constructed at all in this module's tests (its constructor needs a real
 * [android.content.Context], and there is no Robolectric or a mocking library here — see the
 * README — to fake one), so `start`/`pause`/`resume`/`currentAmplitude`/`stopAndFinish`'s own
 * `MediaRecorder`-backed behaviour (including the real meaning of `getMaxAmplitude()`, and
 * whether `pause()`/`resume()` actually behave cleanly against this recorder's specific OGG/Opus
 * output — see that class's own doc on why this round did not verify that against a real
 * microphone) is genuinely untestable here, not merely skipped for convenience.
 */
class VoiceRecorderTest {
    @Test fun elapsedMillisIsZeroBeforeStart() {
        assertEquals(0L, ActiveTimeAccumulator { 1_000L }.elapsedMillis())
    }

    @Test fun elapsedMillisCountsUpWhileRunning() {
        var now = 0L
        val clock = ActiveTimeAccumulator { now }
        clock.start()
        now = 5_000L
        assertEquals(5_000L, clock.elapsedMillis())
        now = 9_000L
        assertEquals(9_000L, clock.elapsedMillis())
    }

    @Test fun pauseFreezesElapsedTime() {
        var now = 0L
        val clock = ActiveTimeAccumulator { now }
        clock.start()
        now = 3_000L
        clock.pause()
        // The whole point of this class (see VoiceRecorder's own doc): time spent paused must
        // never count toward the recording's own duration — a bare `now - startedAt` would get
        // this wrong.
        now = 10_000L
        assertEquals(3_000L, clock.elapsedMillis())
    }

    @Test fun resumeContinuesAccumulatingFromWherePauseLeftOff() {
        var now = 0L
        val clock = ActiveTimeAccumulator { now }
        clock.start()
        now = 3_000L
        clock.pause()
        now = 7_000L // 4s "spent paused", must not count
        clock.resume()
        now = 9_000L // 2s more active time
        assertEquals(5_000L, clock.elapsedMillis())
    }

    @Test fun multiplePauseResumeCyclesAllAccumulate() {
        var now = 0L
        val clock = ActiveTimeAccumulator { now }
        clock.start()
        now = 2_000L; clock.pause() // +2000 active
        now = 2_500L; clock.resume()
        now = 4_500L; clock.pause() // +2000 active
        now = 9_000L; clock.resume()
        now = 10_000L // +1000 active
        assertEquals(5_000L, clock.elapsedMillis())
    }

    @Test fun pauseWhileAlreadyPausedIsANoOp() {
        var now = 0L
        val clock = ActiveTimeAccumulator { now }
        clock.start()
        now = 1_000L
        clock.pause()
        now = 5_000L
        clock.pause() // already paused — must not double-count or shift the frozen value
        assertEquals(1_000L, clock.elapsedMillis())
    }

    @Test fun resumeWhileAlreadyRunningIsANoOp() {
        var now = 0L
        val clock = ActiveTimeAccumulator { now }
        clock.start()
        now = 1_000L
        clock.resume() // never paused — must not reset the running segment's start
        now = 3_000L
        assertEquals(3_000L, clock.elapsedMillis())
    }

    @Test fun isRunningReflectsPauseAndResume() {
        val clock = ActiveTimeAccumulator { 0L }
        assertFalse(clock.isRunning)
        clock.start()
        assertTrue(clock.isRunning)
        clock.pause()
        assertFalse(clock.isRunning)
        clock.resume()
        assertTrue(clock.isRunning)
    }

    @Test fun startResetsAnyPreviouslyAccumulatedTime() {
        var now = 0L
        val clock = ActiveTimeAccumulator { now }
        clock.start()
        now = 5_000L
        clock.pause()
        // A second recording reusing the same accumulator (not how VoiceRecorder actually uses
        // it today — a fresh VoiceRecorder per recording — but the class's own contract should
        // not silently carry stale time over if it ever is reused).
        now = 100_000L
        clock.start()
        assertEquals(0L, clock.elapsedMillis())
        now = 100_500L
        assertEquals(500L, clock.elapsedMillis())
    }
}
