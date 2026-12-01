// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.assist

import kotlinx.coroutines.CoroutineStart
import kotlinx.coroutines.async
import kotlinx.coroutines.runBlocking
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/** A ticker the test fires by hand: records pending callbacks and their delays. */
private class ManualTicker : FrameTicker {
    val pending = mutableListOf<Pair<Long, (Long) -> Unit>>()
    var cancelled = 0
    override fun post(delayMs: Long, onTick: (Long) -> Unit): () -> Unit {
        val entry = delayMs to onTick
        pending += entry
        return { if (pending.remove(entry)) cancelled++ }
    }
    fun fire(nanos: Long) = pending.removeAt(0).second(nanos)
}

class FallbackFrameClockTest {
    private val vsync = ManualTicker()
    private val timer = ManualTicker()
    private val changes = mutableListOf<Boolean>()
    private val clock = FallbackFrameClock(vsync, timer, fallbackMs = 50, blockedFallbackMs = 16) { changes += it }

    private fun frame(fire: () -> Unit): Long = runBlocking {
        val d = async(start = CoroutineStart.UNDISPATCHED) { clock.withFrameNanos { it } }
        fire()
        d.await()
    }

    @Test
    fun vsyncDrivesTheFrameAndCancelsTheTimer() {
        assertEquals(1_000L, frame { vsync.fire(1_000) })
        assertTrue(timer.pending.isEmpty())
        assertEquals(1, timer.cancelled)
        assertFalse(clock.blocked)
        assertTrue(changes.isEmpty())
    }

    @Test
    fun timerRunsTheFrameWhenVsyncIsBlocked() {
        // Samsung BBA: Choreographer frame callbacks never come while the process is "in background".
        assertEquals(5_000L, frame { assertEquals(50L, timer.pending.single().first); timer.fire(5_000) })
        assertTrue(vsync.pending.isEmpty(), "the vsync callback is withdrawn")
        assertTrue(clock.blocked)
        assertEquals(listOf(true), changes)
        assertEquals(1, clock.timerFrames)
        // once blocked, the next frames come at frame rate from the timer
        assertEquals(6_000L, frame { assertEquals(16L, timer.pending.single().first); timer.fire(6_000) })
        assertEquals(listOf(true), changes)
    }

    @Test
    fun vsyncComingBackLeavesBlockedModeAndTimeNeverGoesBack() {
        frame { timer.fire(10_000) }
        // the vsync timestamp is the vsync time, possibly older than the timer frame
        assertEquals(10_001L, frame { vsync.fire(9_000) })
        assertFalse(clock.blocked)
        assertEquals(listOf(true, false), changes)
        assertEquals(50L, run { var d = 0L; frame { d = timer.pending.single().first; vsync.fire(20_000) }; d })
    }

    @Test
    fun aLateSecondTickIsIgnored() {
        var calls = 0
        runBlocking {
            val d = async(start = CoroutineStart.UNDISPATCHED) { clock.withFrameNanos { calls++; it } }
            val late = timer.pending.single().second
            vsync.fire(1)
            late(2) // already cancelled in a real Handler; must be harmless anyway
            assertEquals(1L, d.await())
        }
        assertEquals(1, calls)
    }
}
