// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files.app.provider

import io.github.enricof64.eri.files.FakeBackend
import io.github.enricof64.eri.files.FilesBackend
import io.github.enricof64.eri.files.FilesError
import io.github.enricof64.eri.files.FilesRepository
import io.github.enricof64.eri.files.FolderPage
import io.github.enricof64.eri.files.MemoryFilesCache
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.async
import kotlinx.coroutines.delay
import kotlinx.coroutines.runBlocking
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue

class ProviderListingTest {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default)
    private var clock = 1_800_000_000_000L

    /** Slows the listing down so the first answer is "too slow". */
    private class Slow(private val inner: FakeBackend, var delayMs: Long = 0) : FilesBackend by inner {
        var listCalls = 0
        override suspend fun listFolder(space: String, parent: String?, after: String?, limit: Int): FolderPage {
            listCalls++
            if (delayMs > 0) delay(delayMs)
            return inner.listFolder(space, parent, after, limit)
        }
    }

    private fun fake(files: Int = 0) = FakeBackend().also { f -> repeat(files) { f.addFile("family", "Big/file-${it.toString().padStart(2, '0')}.txt", byteArrayOf(1)) } }
    private fun repo(b: FilesBackend) = FilesRepository(b, "p1", MemoryFilesCache(), now = { clock })
    private fun listing(notified: MutableList<String> = CopyOnWriteArrayList(), latch: CountDownLatch? = null, cap: Int = 5000, page: Int = 500, fast: Long = 1_500) =
        ProviderListing(scope, { clock }, { _, _, parent -> notified += parent.orEmpty(); latch?.countDown() }, cap = cap, pageSize = page, fastMs = fast)

    @Test fun aFolderIsListedFreshWithItsPathsAndRemembered() = runBlocking {
        val f = fake(); val l = listing(); val r = repo(f)
        val r0 = l.children(r, "p1", "alice", null, "")
        assertEquals(listOf("Notes", "Taxes"), r0.items.map { it.item.name })
        assertTrue(!r0.loading && r0.error == null && r0.offline == null)
        val notes = r0.items.first { it.item.name == "Notes" }
        assertEquals("Notes", notes.path)
        assertEquals(notes.item.id, l.known("p1", "alice", notes.item.id)!!.item.id)
    }

    @Test fun pagingFollowsNextUpToTheCapAndSaysSo() = runBlocking {
        val f = fake(files = 9)          // family/Big has 9 files
        val l = listing(cap = 4, page = 3)
        val big = f.listFolder("family").items.first { it.name == "Big" }
        val r = l.children(repo(f), "p1", "family", big.id, "Big")
        assertTrue(r.truncated)
        assertEquals(6, r.items.size, "whole pages until the cap is reached")
        assertNull(r.error)
        val all = listing(cap = 100, page = 3).children(repo(f), "p1", "family", big.id, "Big")
        assertEquals(9, all.items.size); assertTrue(!all.truncated)
    }

    @Test fun whenTheServerIsDownTheLastListIsServedAsOfflineWithItsAge() = runBlocking {
        val f = fake(); val cache = MemoryFilesCache()
        val repo = FilesRepository(f, "p1", cache, now = { clock })
        listing().children(repo, "p1", "alice", null, "")
        clock += 3_600_000
        f.failures.addLast(FilesError.Unreachable("down"))
        val r = listing().children(repo, "p1", "alice", null, "")
        assertEquals(listOf("Notes", "Taxes"), r.items.map { it.item.name })
        assertNotNull(r.offline)
        assertEquals(3_600_000L, r.offline!!.ageMs)
        assertNull(r.error)
    }

    @Test fun nothingCachedAndNoServerIsAnErrorWithNoRows() = runBlocking {
        val f = fake(); f.failures.addLast(FilesError.Unreachable("down"))
        val r = listing().children(repo(f), "p1", "alice", null, "")
        assertTrue(r.items.isEmpty())
        assertTrue(r.error is FilesError.Unreachable)
    }

    @Test fun anErrorIsNotFreshSoTheNextQueryTriesAgain() = runBlocking {
        val f = fake(); val s = Slow(f); val l = listing(); val r = repo(s)
        f.failures.addLast(FilesError.Unreachable("down"))
        assertTrue(l.children(r, "p1", "alice", null, "").error != null)
        assertEquals(2, l.children(r, "p1", "alice", null, "").items.size)
        assertEquals(2, s.listCalls)
    }

    @Test fun aSlowListingReturnsWhatIsKnownThenNotifiesAndTheRequeryStartsNothing() = runBlocking {
        val f = fake(); val s = Slow(f); val cache = MemoryFilesCache()
        val r = FilesRepository(s, "p1", cache, now = { clock })
        // a first, fast run fills the cache of the phone
        listing().children(r, "p1", "alice", null, "")
        clock += 60_000                                        // past the fresh window
        val notified = CopyOnWriteArrayList<String>(); val latch = CountDownLatch(1)
        val l = listing(notified, latch, fast = 50)
        s.delayMs = 400
        val first = l.children(r, "p1", "alice", null, "")
        assertTrue(first.loading, "too slow: known rows with loading")
        assertEquals(listOf("Notes", "Taxes"), first.items.map { it.item.name }, "the cached page comes first")
        assertTrue(latch.await(5, TimeUnit.SECONDS), "a change notification follows the answer")
        val calls = s.listCalls
        val again = l.children(r, "p1", "alice", null, "")
        assertTrue(!again.loading)
        assertEquals(calls, s.listCalls, "the re-query after the notification starts no new fetch")
    }

    @Test fun twoQueriesOfOneFolderShareOneFetch() = runBlocking {
        val f = fake(); val s = Slow(f, delayMs = 200); val l = listing(); val r = repo(s)
        val a = async(Dispatchers.Default) { l.children(r, "p1", "alice", null, "") }
        val b = async(Dispatchers.Default) { l.children(r, "p1", "alice", null, "") }
        assertEquals(2, a.await().items.size); assertEquals(2, b.await().items.size)
        assertEquals(1, s.listCalls)
    }

    @Test fun aFolderWhoseInvalidationWasAskedIsFetchedAgain() = runBlocking {
        val f = fake(); val s = Slow(f); val l = listing(); val r = repo(s)
        l.children(r, "p1", "alice", null, "")
        l.children(r, "p1", "alice", null, "")
        assertEquals(1, s.listCalls)
        l.invalidate("p1", "alice", null)
        l.children(r, "p1", "alice", null, "")
        assertEquals(2, s.listCalls)
    }

    @Test fun aFolderWithAnUnknownPathIsNeverFetchedThroughTheRepository() = runBlocking {
        val f = fake(); val s = Slow(f); val l = listing(); val r = repo(s)
        val notes = f.listFolder("alice").items.first { it.name == "Notes" }
        val res = l.children(r, "p1", "alice", notes.id, null)
        assertEquals(0, s.listCalls, "a wrong path would poison the cache the app's own screens read")
        assertTrue(res.items.isEmpty() && res.error != null)
        // once the app's own cache has it, the same call serves it read-only
        r.folder("alice", notes.id, "Notes")
        assertEquals(2, l.children(r, "p1", "alice", notes.id, null).items.size)
    }

    @Test fun thePathsInTheCacheAreTheOnesGivenForTheFolder() = runBlocking {
        val f = fake(); val r = repo(f)
        val taxes = f.listFolder("alice").items.first { it.name == "Taxes" }
        val res = listing().children(r, "p1", "alice", taxes.id, "Taxes")
        assertEquals(listOf("Taxes/2026"), res.items.map { it.path })
        assertEquals("Taxes/2026", r.cachedFolder("alice", taxes.id, "")!!.data.entries.single().path)
    }
}
