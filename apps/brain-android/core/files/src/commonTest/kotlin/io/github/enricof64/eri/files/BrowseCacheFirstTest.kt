// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.flow.toList
import kotlinx.coroutines.launch
import kotlinx.coroutines.test.UnconfinedTestDispatcher
import kotlinx.coroutines.test.runCurrent
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertIs
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** The browser shows the last list of a folder at once and refreshes it behind (A of the offline work). */
@OptIn(ExperimentalCoroutinesApi::class)
class BrowseCacheFirstTest {
    private val fake = FakeBackend()
    private var now = 1_800_000_000_000L
    private val cache = MemoryFilesCache()

    /** A backend whose folder listing waits for [gate] (when set), so a test can look at the screen while the server is "slow". */
    private class Slow(val inner: FakeBackend) : FilesBackend by inner {
        var gate: CompletableDeferred<Unit>? = null
        var calls = 0
        override suspend fun listFolder(space: String, parent: String?, after: String?, limit: Int): FolderPage {
            calls++
            gate?.await()
            return inner.listFolder(space, parent, after, limit)
        }
    }

    private val slow = Slow(fake)
    private val repo = FilesRepository(slow, "alice", cache, now = { now })
    private fun controller() = BrowseController(repo, MemoryPinStore()) { now }

    private suspend fun primeCache() {
        val c = controller()
        c.openSpace(fake.spaces().first { it.name == "alice" })
        assertTrue(c.state.value.entries.isNotEmpty())
    }

    @Test fun theCacheIsShownBeforeTheNetworkAnswersThenTheLiveListReplacesIt() = runTest(UnconfinedTestDispatcher()) {
        primeCache()
        now += 5 * 60_000
        val ctl = controller()
        val gate = CompletableDeferred<Unit>().also { slow.gate = it }
        val job = launch { ctl.openSpace(fake.spaces().first { it.name == "alice" }) }
        runCurrent()
        val early = ctl.state.value
        assertTrue(early.entries.isNotEmpty(), "the cached list is on screen while the server has not answered")
        assertFalse(early.loading, "no spinner in place of the list")
        assertTrue(early.refreshing); assertNull(early.offline, "this is a refresh, not offline")
        assertEquals(5 * 60_000L, early.stale?.ageMs)
        gate.complete(Unit); job.join()
        val done = ctl.state.value
        assertFalse(done.refreshing); assertNull(done.stale); assertNull(done.offline)
        assertEquals(now, done.updatedAtMs)
        assertEquals(early.entries.map { it.path }, done.entries.map { it.path })
    }

    @Test fun theListNeverGoesBlankWhileItRefreshes() = runTest(UnconfinedTestDispatcher()) {
        primeCache()
        val ctl = controller()
        val seen = ArrayList<BrowseState>()
        val watcher = launch { ctl.state.collect { seen += it } }
        ctl.openSpace(fake.spaces().first { it.name == "alice" })
        watcher.cancel()
        // from the first state that shows the folder on, no state has an empty list: no flicker
        val first = seen.indexOfFirst { it.crumbs.isNotEmpty() }
        assertTrue(first >= 0)
        assertTrue(seen.drop(first).all { it.entries.isNotEmpty() }, "an empty list appeared between the cache and the answer")
    }

    @Test fun refreshingAFolderAlreadyShownKeepsItsListOnScreen() = runTest(UnconfinedTestDispatcher()) {
        val ctl = controller()
        ctl.openSpace(fake.spaces().first { it.name == "alice" })
        val before = ctl.state.value.entries
        val gate = CompletableDeferred<Unit>().also { slow.gate = it }
        val job = launch { ctl.refresh() }
        runCurrent()
        assertEquals(before, ctl.state.value.entries)
        assertTrue(ctl.state.value.refreshing)
        gate.complete(Unit); job.join()
        assertEquals(before, ctl.state.value.entries)
    }

    @Test fun withoutACacheTheScreenLoadsAsBefore() = runTest(UnconfinedTestDispatcher()) {
        val ctl = controller()
        val gate = CompletableDeferred<Unit>().also { slow.gate = it }
        val job = launch { ctl.openSpace(fake.spaces().first { it.name == "alice" }) }
        runCurrent()
        assertTrue(ctl.state.value.loading); assertTrue(ctl.state.value.entries.isEmpty()); assertFalse(ctl.state.value.refreshing)
        gate.complete(Unit); job.join()
        assertTrue(ctl.state.value.entries.isNotEmpty()); assertFalse(ctl.state.value.loading)
    }

    @Test fun withNoNetworkTheCacheStaysAndTheOfflineBannerTakesOver() = runTest(UnconfinedTestDispatcher()) {
        primeCache()
        val alice = fake.spaces().first { it.name == "alice" }
        now += 3_600_000
        fake.failures.add(FilesError.Unreachable())
        val ctl = controller()
        ctl.openSpace(alice)
        val s = ctl.state.value
        assertNotNull(s.offline); assertEquals(3_600_000L, s.offline?.ageMs)
        assertTrue(s.entries.isNotEmpty()); assertFalse(s.refreshing); assertNull(s.stale); assertNull(s.updatedAtMs)
    }

    @Test fun aRefusalIsNeverMaskedByTheCacheThatWasShown() = runTest(UnconfinedTestDispatcher()) {
        primeCache()
        val alice = fake.spaces().first { it.name == "alice" }
        fake.failures.add(FilesError.Unauthorized()); fake.failures.add(FilesError.Unauthorized())
        val ctl = controller()
        ctl.openSpace(alice)
        val s = ctl.state.value
        assertIs<FilesError.Unauthorized>(s.error)
        assertTrue(s.entries.isEmpty()); assertFalse(s.refreshing); assertNull(s.stale)
    }

    @Test fun anOlderFolderAnsweringLateDoesNotReplaceTheOneNowOpen() = runTest(UnconfinedTestDispatcher()) {
        primeCache()
        val ctl = controller()
        ctl.openSpace(fake.spaces().first { it.name == "alice" })
        val taxes = ctl.state.value.entries.first { it.item.name == "Taxes" }
        ctl.open(taxes) // Taxes is now cached too
        val gate = CompletableDeferred<Unit>().also { slow.gate = it }
        val slowGo = launch { ctl.refresh() }   // Taxes, waiting on the server
        runCurrent()
        slow.gate = null
        ctl.back()                              // the person goes back to the space root meanwhile
        gate.complete(Unit); slowGo.join()
        assertEquals(1, ctl.state.value.crumbs.size)
    }

    @Test fun aFolderNeverOpenedOfflineShowsTheErrorAloneNotTheBannerOfTheFolderBefore() = runTest(UnconfinedTestDispatcher()) {
        primeCache()
        val alice = fake.spaces().first { it.name == "alice" }
        val ctl = controller()
        fake.failures.add(FilesError.Unreachable())
        ctl.openSpace(alice)
        assertNotNull(ctl.state.value.offline, "the cached folder shows the offline banner")
        val taxes = ctl.state.value.entries.first { it.item.name == "Taxes" }   // never opened: no cache
        fake.failures.add(FilesError.Unreachable())
        ctl.open(taxes)
        val s = ctl.state.value
        assertNull(s.offline, "no stale banner next to the error")
        assertNotNull(s.error); assertTrue(s.entries.isEmpty())
    }

    @Test fun whileAnUncachedFolderLoadsTheBannerOfTheFolderBeforeIsGone() = runTest(UnconfinedTestDispatcher()) {
        primeCache()
        val alice = fake.spaces().first { it.name == "alice" }
        val ctl = controller()
        fake.failures.add(FilesError.Unreachable())
        ctl.openSpace(alice)
        val taxes = ctl.state.value.entries.first { it.item.name == "Taxes" }
        val gate = CompletableDeferred<Unit>().also { slow.gate = it }
        val job = launch { ctl.open(taxes) }
        runCurrent()
        assertNull(ctl.state.value.offline); assertTrue(ctl.state.value.loading)
        gate.complete(Unit); job.join()
    }
}
