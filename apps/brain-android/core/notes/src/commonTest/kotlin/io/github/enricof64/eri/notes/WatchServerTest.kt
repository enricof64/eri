// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.notes

import io.github.enricof64.eri.notes.ui.watchServer
import io.github.enricof64.eri.shared.net.ServerReachability
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.launch
import kotlinx.coroutines.test.advanceTimeBy
import kotlinx.coroutines.test.runCurrent
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals

@OptIn(ExperimentalCoroutinesApi::class)
class WatchServerTest {
    private var now = 1_000L
    private val reach = ServerReachability(backoffMs = 60_000) { now }

    @Test
    fun `a server that was never down does not trigger a second sync`() = runTest {
        var syncs = 0
        val job = launch { watchServer(reach, 15_000) { syncs++ } }
        runCurrent()
        advanceTimeBy(60_000)
        assertEquals(0, syncs)
        job.cancel()
    }

    @Test
    fun `after a failure it polls the back-off and syncs once when the server is back`() = runTest {
        var syncs = 0
        val job = launch { watchServer(reach, 15_000) { syncs++ } }
        runCurrent()
        reach.markServerFailure()
        runCurrent()
        assertEquals(false, reach.onlineFlow.value)
        // still inside the back-off: polled, still down
        now += 30_000
        advanceTimeBy(15_000 * 2 + 1)
        assertEquals(0, syncs)
        // the back-off ends by itself: the next poll flips the flow and one sync runs
        now += 40_000
        advanceTimeBy(15_000 + 1)
        runCurrent()
        assertEquals(1, syncs)
        assertEquals(true, reach.onlineFlow.value)
        job.cancel()
    }
}
