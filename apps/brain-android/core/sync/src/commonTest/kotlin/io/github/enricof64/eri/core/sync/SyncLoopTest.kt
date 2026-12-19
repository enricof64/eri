// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.core.sync

import io.github.enricof64.eri.shared.net.ServerReachability
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.test.advanceTimeBy
import kotlinx.coroutines.test.runCurrent
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

class SyncLoopTest {
    private data class Rep(override val offline: Boolean) : SyncOutcome

    private class Loop(reach: ServerReachability?, scope: CoroutineScope, debounceMs: Long = 100) :
        SyncLoop<Rep>(reach, scope, debounceMs) {
        var runs = 0
        var nextOffline = false
        var gate: CompletableDeferred<Unit>? = null
        val reports = mutableListOf<Rep>()
        var counts = SyncCounts(pending = 3, lastSyncAt = 42, error = "x.err", conflicts = 1)
        var failWith: Exception? = null
        override suspend fun runSync(): Rep { runs++; gate?.await(); failWith?.let { throw it }; return Rep(nextOffline) }
        override suspend fun counts() = counts
        override fun onReport(report: Rep) { reports += report }
    }

    @Test fun skipsWhileOfflineUnlessForced() = runTest {
        val reach = ServerReachability(clock = { 1_000 })
        reach.onNetwork(validated = false)
        val loop = Loop(reach, backgroundScope)
        assertNull(loop.syncNow())
        assertEquals(0, loop.runs)
        assertEquals(3, loop.status.value.pending)   // refreshed anyway
        assertEquals(Rep(false), loop.syncNow(force = true))
        assertEquals(1, loop.runs)
        assertEquals(listOf(Rep(false)), loop.reports)
    }

    @Test fun anEngineFailureDoesNotLeaveTheLoopRunningOrCrash() = runTest {
        val loop = Loop(null, backgroundScope)
        loop.failWith = IllegalStateException("disk full")
        assertNull(loop.syncNow())
        assertFalse(loop.status.value.running)
        assertEquals("IllegalStateException", loop.status.value.error)
        // the next sync starts clean
        loop.failWith = null
        assertEquals(Rep(false), loop.syncNow())
        assertFalse(loop.status.value.running)
    }

    @Test fun feedsReachabilityAndStatus() = runTest {
        val reach = ServerReachability(clock = { 1_000 })
        val loop = Loop(reach, backgroundScope)
        loop.nextOffline = true
        loop.syncNow()
        assertFalse(reach.online())
        assertTrue(loop.status.value.offline)
        loop.nextOffline = false
        loop.syncNow(force = true)
        assertTrue(reach.online())
        val st = loop.status.value
        assertFalse(st.offline || st.running)
        assertEquals(SyncStatus(lastSyncAt = 42, pending = 3, conflicts = 1, error = "x.err"), st)
    }

    @Test fun requestSoonDebouncesAndNeverCancelsARunningSync() = runTest {
        val loop = Loop(null, backgroundScope)
        loop.requestSoon(); advanceTimeBy(50)
        loop.requestSoon(); advanceTimeBy(50)
        assertEquals(0, loop.runs)   // the wait restarted
        loop.gate = CompletableDeferred()
        advanceTimeBy(60); runCurrent()
        assertEquals(1, loop.runs)
        assertTrue(loop.status.value.running)
        loop.requestSoon()           // an edit while the sync is in flight
        runCurrent()
        loop.gate!!.complete(Unit); runCurrent()
        assertEquals(listOf(Rep(false)), loop.reports)   // the running one finished
        loop.gate = null
        advanceTimeBy(200); runCurrent()   // backgroundScope: advanceUntilIdle would not run it
        assertEquals(2, loop.runs)   // and the edit got its own sync
    }

    @Test fun stopDropsTheQueuedSync() = runTest {
        val loop = Loop(null, backgroundScope)
        loop.requestSoon()
        loop.stop()
        advanceTimeBy(200); runCurrent()   // backgroundScope: advanceUntilIdle would not run it
        assertEquals(0, loop.runs)
    }
}
