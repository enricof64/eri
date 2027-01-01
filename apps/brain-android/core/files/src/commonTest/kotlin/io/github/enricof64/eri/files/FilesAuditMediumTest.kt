// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.async
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.yield
import kotlin.test.Test
import kotlin.test.assertContentEquals
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertFalse
import kotlin.test.assertIs
import kotlin.test.assertTrue

/** Robustness of the queue, the browser and the downloads (invented data: Alice's space). */
class FilesAuditMediumTest {
    private val fake = FakeBackend()
    private val bytes = ByteArray(700) { (it % 251).toByte() }
    private val src = object : UploadSource {
        override suspend fun read(source: String, offset: Long, max: Int) = bytes.copyOfRange(offset.toInt(), minOf(bytes.size, offset.toInt() + max))
    }
    private var now = 1_800_000_000_000L

    private fun job() = UploadJob("j1", "alice", UploadRequest("0190c0de-0000-4000-8000-0000000000c1", "Notes/scan.bin", bytes.size.toLong(), createOnly = true), "src", 1)

    // ---- a passing 401 ----
    @Test fun aPassingUnauthorizedInAnUploadIsTriedOnceMoreAndDoesNotBlockTheJob() = runTest {
        val store = MemoryUploadStore().also { it.save(job()) }
        fake.failures.add(FilesError.Unauthorized("key rotated"))
        val d = UploadDriver(fake, store, src, { now }, chunkBytes = 300)
        assertEquals(UploadDriver.Step.Idle, d.run("j1"))
        assertEquals(UploadState.DONE, store.get("j1")!!.state)
    }

    @Test fun anUnauthorizedThatStaysBlocksTheJobForAuth() = runTest {
        val store = MemoryUploadStore().also { it.save(job()) }
        fake.failures.add(FilesError.Unauthorized("one")); fake.failures.add(FilesError.Unauthorized("two"))
        val d = UploadDriver(fake, store, src, { now }, chunkBytes = 300)
        d.run("j1")
        val j = store.get("j1")!!
        assertEquals(UploadState.BLOCKED, j.state); assertEquals(BlockReason.AUTH, j.blocked)
    }

    @Test fun aWriteAfterAPassingUnauthorizedStillGoesThrough() = runTest {
        fake.failures.add(FilesError.Unauthorized("restart"))
        var n = 0
        val c = WriteController(fake, "alice", { "0190c0de-0000-4000-8000-" + (++n).toString().padStart(12, '0') }, { 1_800_000_000L })
        assertIs<WriteResult.Done>(c.mkdir("Notes", "Drafts", emptyList()))
    }

    @Test fun theStepCapGrowsWithTheFileSoAHugeUploadIsNotStopped() {
        assertEquals(100_000, UploadDriver.maxStepsFor(1_000L))
        assertTrue(UploadDriver.maxStepsFor(40L * 1024 * 1024 * 1024) > 100_000, "a 40 GiB file is 160k blocks")
    }

    @Test fun uploadBusyIsATryLaterNotAGiveUp() {
        val e = FilesError.fromHttp(409, """{"error":{"code":"upload_busy","message":"another request is using this upload"}}""")
        assertIs<FilesError.Busy>(e)
        assertFalse(e.retry == Retry.NEVER)
    }

    @Test fun aFullDiskWhenQueueingIsAnErrorForThePersonNotACrash() {
        val broken = object : UploadStore by MemoryUploadStore() {
            override fun save(job: UploadJob) = throw IllegalStateException("database or disk is full")
        }
        val m = UploadManager(fake, broken, src, { now })
        val r = assertIs<EnqueueResult.Rejected>(m.enqueue("alice", "Notes", "scan.bin", 10, "ref"))
        assertIs<FilesError.LocalCopy>(r.error())
    }

    // ---- the browser ----
    /** A backend whose listing of one folder waits until the test lets it go. */
    private class Gated(val inner: FakeBackend, val gate: CompletableDeferred<Unit>, val slowParent: () -> String?) : FilesBackend by inner {
        override suspend fun listFolder(space: String, parent: String?, after: String?, limit: Int): FolderPage {
            if (parent != null && parent == slowParent()) gate.await()
            return inner.listFolder(space, parent, after, limit)
        }
    }

    @Test fun anAnswerForAFolderThatWasLeftNeverReplacesTheOneNowOpen() = runTest {
        val gate = CompletableDeferred<Unit>()
        var slow: String? = null
        val repo = FilesRepository(Gated(fake, gate) { slow }, "alice", MemoryFilesCache(), now = { now })
        val ctl = BrowseController(repo, MemoryPinStore()) { now }
        val space = fake.spaces().first { it.name == "alice" }
        ctl.openSpace(space)
        val taxes = ctl.state.value.entries.first { it.item.name == "Taxes" }
        val notes = ctl.state.value.entries.first { it.item.name == "Notes" }
        slow = taxes.item.id
        val late = async { ctl.open(taxes) }          // Taxes is slow
        yield()
        ctl.openFolder(Crumb("alice", notes.item.id, notes.path, "Notes"))   // the person went somewhere else meanwhile
        gate.complete(Unit)
        late.await()
        assertEquals("Notes", ctl.current?.title)
        assertTrue(ctl.state.value.entries.none { it.path.startsWith("Taxes") }, "the late answer was dropped")
    }

    // ---- the repository ----
    private class FullCache : FilesCache {
        override fun get(key: String): CachedEntry? = null
        override fun put(key: String, entry: CachedEntry) = throw IllegalStateException("disk full")
        override fun remove(key: String) {}
        override fun clear() {}
    }

    @Test fun aCacheThatCannotBeWrittenDoesNotTurnAGoodAnswerIntoACrash() = runTest {
        val repo = FilesRepository(fake, "alice", FullCache(), now = { now })
        assertIs<FilesLoad.Ready<*>>(repo.spaces())
    }

    @Test fun aSearchIsNotKeptInTheCache() = runTest {
        val cache = MemoryFilesCache()
        val repo = FilesRepository(fake, "alice", cache, now = { now })
        assertIs<FilesLoad.Ready<*>>(repo.search("declaration"))
        assertTrue(cache.scan("").isEmpty() || cache.scan("").none { it.first.contains("search") })
    }

    // ---- downloads ----
    @Test fun theHashCheckAcceptsTheRightBytesAndRefusesOthers() {
        val data = ByteArray(5000) { (it * 7).toByte() }
        val good = Blake3().also { it.update(data) }.hexDigest()
        ContentCheck(good).also { c -> data.toList().chunked(1500).forEach { c.feed(it.toByteArray()) }; c.verify() }
        val bad = ContentCheck(good).also { it.feed(data.copyOf().also { d -> d[10] = 0 }) }
        assertFailsWith<FilesError.HashMismatch> { bad.verify() }
        ContentCheck(null).also { it.feed(data); it.verify() }   // nothing to compare: not checked
    }

    @Test fun aResumedPartialFileIsCountedInTheHash() {
        val data = ByteArray(3000) { (it % 13).toByte() }
        val good = Blake3().also { it.update(data) }.hexDigest()
        val c = ContentCheck(good)
        c.feedExisting(1200) { o, max -> data.copyOfRange(o.toInt(), o.toInt() + max) }
        c.feed(data.copyOfRange(1200, 3000))
        c.verify()
    }

    @Test fun aPieceOfAnotherRevisionIsRecognisedByItsEtag() {
        assertFalse(ContentRevision.differs("1-ab", "\"1-ab\""))
        assertFalse(ContentRevision.differs("1-ab", "W/\"1-ab\""))
        assertTrue(ContentRevision.differs("1-ab", "\"2-cd\""))
        assertFalse(ContentRevision.differs("1-ab", null), "no header: nothing to compare")
        assertFalse(ContentRevision.differs("", "\"2-cd\""))
    }

    // ---- the session ----
    @Test fun aRejectedSessionIsDroppedAndTheNextCallMintsANewOne() = runTest {
        var minted = 0
        val p = FilesSessionProvider({ SessionGrant("s${++minted}", 600) }, { now }, { 0.5 })
        val eri = "sbmcp_" + "a".repeat(40)
        val first = p.tokenFor(eri)
        p.rejected()
        assertTrue(p.tokenFor(eri) != first)
    }

    @Test fun cancellationIsNotSwallowedByTheHelper() = runTest {
        assertFailsWith<kotlinx.coroutines.CancellationException> { runCatchingCancellable { throw kotlinx.coroutines.CancellationException("stop") } }
        assertTrue(runCatchingCancellable { error("x") }.isFailure)
        assertContentEquals(byteArrayOf(1), runCatchingCancellable { byteArrayOf(1) }.getOrNull())
    }
}
