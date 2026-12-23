// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

import kotlinx.coroutines.async
import kotlinx.coroutines.launch
import kotlinx.coroutines.test.runCurrent
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/** The pieces the background worker and the share sheet stand on, as pure logic. */
class UploadS3Test {
    private val fake = FakeBackend()
    private val store = MemoryUploadStore()
    private val bytes = ByteArray(300) { it.toByte() }
    private val src = object : UploadSource {
        override suspend fun read(source: String, offset: Long, max: Int) = bytes.copyOfRange(offset.toInt(), minOf(bytes.size, offset.toInt() + max))
    }
    private var now = 1_800_000_000_000L
    private val mgr = UploadManager(fake, store, src, { now }, chunkBytes = 128)

    @Test fun uniqueNamesKeepTheExtensionAndTheNameRules() {
        assertEquals("a.txt", FilesNames.uniqueName("a.txt", listOf("b.txt"), NoNormalizer))
        assertEquals("a (2).txt", FilesNames.uniqueName("a.txt", listOf("A.TXT"), NoNormalizer))
        assertEquals("a (3).txt", FilesNames.uniqueName("a.txt", listOf("a.txt", "a (2).txt"), NoNormalizer))
        assertEquals("noext (2)", FilesNames.uniqueName("noext", listOf("noext"), NoNormalizer))
        assertEquals(".hidden (2)", FilesNames.uniqueName(".hidden", listOf(".hidden"), NoNormalizer))
        val long = "x".repeat(250) + ".pdf"
        val u = FilesNames.uniqueName(long, listOf(long), NoNormalizer)
        assertTrue(FilesNames.isValid(u) && u.endsWith(" (2).pdf"), u)
    }

    @Test fun sharedFilesAreQueuedWithNumbersNotRefusedAndGoToTheFolder() = runTest {
        mgr.start()
        val n = mgr.enqueueIncoming("alice", "Notes",
            listOf(IncomingFile("shopping.md", 300, "file:/p/1"), IncomingFile("scan.bin", 300, "file:/p/2"), IncomingFile("scan.bin", 300, "file:/p/3")),
            existingNames = listOf("shopping.md"))
        assertEquals(3, n)
        assertEquals(setOf("Notes/shopping (2).md", "Notes/scan.bin", "Notes/scan (2).bin"), mgr.jobs.value.map { it.request.path }.toSet())
        assertTrue(mgr.jobs.value.all { it.request.createOnly })
        assertEquals(null, mgr.drain())
        assertTrue(mgr.jobs.value.all { it.state == UploadState.DONE })
        assertEquals(3, mgr.finished.value)
    }

    @Test fun startRunsItsRestartTransitionOnce() {
        val j = UploadJob("l1", "alice", UploadRequest("0190c0de-0000-4000-8000-000000000001", "Notes/x.bin", 300, createOnly = true), "file:/p", 1, state = UploadState.COMMITTING, uploadId = "u")
        store.save(j)
        val m = UploadManager(fake, store, src, { now })
        m.start()
        val afterFirst = store.load().single()
        assertEquals(UploadState.CHECKING, afterFirst.state)    // a lost commit is looked up, never repeated
        store.save(afterFirst.copy(state = UploadState.UPLOADING))
        m.start()                                                // a second call (a worker starting) must not touch it again
        assertEquals(UploadState.UPLOADING, store.load().single().state)
    }

    @Test fun aDrainCancelledInsideACommitLeavesThatJobAskingFirstAndTouchesNoOther() = runTest {
        mgr.start()
        mgr.enqueue("alice", "Notes", "one.bin", 300, "r1")
        now += 1_000                                    // the drain runs the OLDEST job first: equal times fall back to a random id, so one.bin was not always first
        mgr.enqueue("alice", "Notes", "two.bin", 300, "r2")
        // a third job that another worker has in flight: it must not be reset by this one being stopped
        val other = UploadJob("zz", "alice", UploadRequest(OpIds.newId(), "Notes/three.bin", 300, createOnly = true), "r3", 9_999_999_999_999L, state = UploadState.UPLOADING, uploadId = "u3", offset = 128, offsetVerified = true)
        store.save(other)
        fake.hangOnCommit = true
        val d = launch { mgr.drain() }
        runCurrent()                                    // the first job is now inside its commit
        d.cancel(); d.join()
        val jobs = store.load().associateBy { it.request.path }
        assertEquals(UploadState.CHECKING, jobs.getValue("Notes/one.bin").state)      // lost answer: looked up, never repeated
        assertEquals(UploadState.QUEUED, jobs.getValue("Notes/two.bin").state)
        assertEquals(other, jobs.getValue("Notes/three.bin"))                        // untouched
    }

    @Test fun aFileThatCannotBeReadStopsOnlyItsJob() = runTest {
        val broken = object : UploadSource {
            override suspend fun read(source: String, offset: Long, max: Int): ByteArray =
                if (source == "bad") throw RuntimeException("gone") else bytes.copyOfRange(offset.toInt(), minOf(bytes.size, offset.toInt() + max))
        }
        val m = UploadManager(fake, store, broken, { now }, chunkBytes = 128)
        m.enqueue("alice", "Notes", "a-bad.bin", 300, "bad")
        now += 1_000
        m.enqueue("alice", "Notes", "b-good.bin", 300, "good")
        assertEquals(null, m.drain())                      // nothing is waiting for a time: the bad job is not retried in a loop
        val jobs = store.load().associateBy { it.request.path }
        assertEquals(UploadState.BLOCKED, jobs.getValue("Notes/a-bad.bin").state)
        assertEquals(BlockReason.GAVE_UP, jobs.getValue("Notes/a-bad.bin").blocked)
        assertEquals(UploadState.DONE, jobs.getValue("Notes/b-good.bin").state)
        assertFalse(m.hasPending())
    }

    @Test fun finishedJobsAreForgottenOnRequest() = runTest {
        mgr.enqueue("alice", "Notes", "a.bin", 300, "r")
        mgr.drain()
        assertEquals(UploadState.DONE, store.load().single().state)
        mgr.dismissFinished()
        assertTrue(store.load().isEmpty() && mgr.jobs.value.isEmpty())
        assertEquals(1, mgr.finished.value)
    }

    @Test fun twoDrainsNeverRunTheSameJobTwice() = runTest {
        mgr.enqueue("alice", "Notes", "scan.bin", 300, "ref")
        val a = async { mgr.drain() }
        val b = async { mgr.drain() }
        a.await(); b.await()
        assertEquals(1, fake.callLog.count { it == "commitUpload" }, fake.callLog.toString())
        assertEquals(UploadState.DONE, mgr.jobs.value.single().state)
    }

    @Test fun hasPendingIgnoresWhatWaitsForAPerson() {
        assertFalse(mgr.hasPending())
        mgr.enqueue("alice", "Notes", "a.bin", 10, "r")
        assertTrue(mgr.hasPending())
        store.save(store.load().single().copy(state = UploadState.BLOCKED, blocked = BlockReason.QUOTA))
        assertFalse(mgr.hasPending())
    }

    // ---- the worker's rule ----
    private fun job(id: String, state: UploadState = UploadState.QUEUED, notBefore: Long = 0, offset: Long = 0) =
        UploadJob(id, "alice", UploadRequest(OpIds.newId(), "Notes/$id", 10), "r", 1, state = state, notBeforeMs = notBefore, offset = offset)

    @Test fun theWorkerStaysForAShortBackoffAndLeavesForALongOne() {
        val j = listOf(job("a", notBefore = 1_020_000))
        assertEquals(WorkNext.WaitHere(20_000), UploadWorkPlan.after(j, j, 1_020_000, 1_000_000))
        assertEquals(WorkNext.WakeLater(120_000), UploadWorkPlan.after(j, j, 1_120_000, 1_000_000))
        assertEquals(WorkNext.WaitHere(0), UploadWorkPlan.after(j, j, 999_000, 1_000_000))
    }

    @Test fun aLongBackoffDoesNotHoldBackJobsThatCanRunNow() {
        // 9 jobs, the round ran 8, one of them is in backoff: the ninth can run now, so the worker goes again instead of waiting
        val before = List(9) { job("j$it") }
        val after = List(7) { job("j$it", UploadState.DONE) } + job("b", notBefore = 9_000_000) + job("j8")
        assertEquals(WorkNext.WaitHere(0), UploadWorkPlan.after(before, after, 9_000_000, 1_000))
        // with nothing else runnable it does wait for the backoff
        val only = listOf(job("b", notBefore = 9_000_000))
        assertEquals(WorkNext.WakeLater(8_999_000), UploadWorkPlan.after(listOf(job("b")), only, 9_000_000, 1_000))
    }

    @Test fun theWorkerFinishesWhenNothingIsLeftOrOnlyAPersonCanMoveIt() {
        val done = listOf(job("a", UploadState.DONE))
        assertEquals(WorkNext.Finished, UploadWorkPlan.after(done, done, null, 5))
        val blocked = listOf(job("b", UploadState.BLOCKED))
        assertEquals(WorkNext.Finished, UploadWorkPlan.after(blocked, blocked, null, 5))
    }

    @Test fun aRoundCutAtItsLimitGoesAgainButNeverLoopsWithoutProgress() {
        val before = listOf(job("a"), job("b"))
        val after = listOf(job("b"), job("a", UploadState.UPLOADING, offset = 5))
        assertEquals(WorkNext.WaitHere(0), UploadWorkPlan.after(before, after, null, 5))
        assertEquals(WorkNext.Finished, UploadWorkPlan.after(after, after, null, 5))
    }
}
