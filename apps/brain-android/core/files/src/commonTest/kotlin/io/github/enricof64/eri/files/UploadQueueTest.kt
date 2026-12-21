// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertIs
import kotlin.test.assertNull
import kotlin.test.assertTrue

class UploadQueueTest {
    private fun job(id: String, path: String, at: Long, state: UploadState = UploadState.QUEUED, space: String = "alice") =
        UploadJob(id, space, UploadRequest("0190c0de-0000-4000-8000-" + id.padStart(12, '0'), path, 10), "src-$id", at, state)

    private val online = RunConditions(online = true)

    @Test fun rejectsInvalidPaths() {
        val q = UploadQueue(emptyList())
        assertEquals(BlockReason.INVALID_NAME, assertIs<EnqueueResult.Rejected>(q.enqueue(job("1", "a/../b", 1))).reason)
        assertEquals(BlockReason.INVALID_NAME, assertIs<EnqueueResult.Rejected>(q.enqueue(job("1", "x/.eri-root", 1))).reason)
        assertEquals(BlockReason.INVALID_NAME, assertIs<EnqueueResult.Rejected>(q.enqueue(job("1", "", 1))).reason)
        assertIs<EnqueueResult.Queued>(q.enqueue(job("1", "Notes/ok.txt", 1)))
    }

    @Test fun caseCollisionWithAnotherQueuedUploadIsRejectedBeforeSending() {
        val q = UploadQueue(listOf(job("1", "Notes/A.txt", 1)))
        val r = assertIs<EnqueueResult.Rejected>(q.enqueue(job("2", "Notes/a.txt", 2)))
        assertEquals(BlockReason.NAME_COLLISION, r.reason); assertEquals("1", r.with)
    }

    @Test fun caseCollisionWithAnExistingNameInTheFolderIsRejected() {
        val q = UploadQueue(emptyList())
        assertEquals(BlockReason.NAME_COLLISION, assertIs<EnqueueResult.Rejected>(q.enqueue(job("1", "Notes/REPORT.pdf", 1), listOf("report.pdf"))).reason)
        // the very same spelling is a replace, which is allowed
        assertIs<EnqueueResult.Queued>(q.enqueue(job("1", "Notes/report.pdf", 1), listOf("report.pdf")))
    }

    @Test fun theSameNameInAnotherFolderOrSpaceDoesNotCollide() {
        val q = UploadQueue(listOf(job("1", "Notes/A.txt", 1)))
        assertIs<EnqueueResult.Queued>(q.enqueue(job("2", "Taxes/a.txt", 2)))
        assertIs<EnqueueResult.Queued>(q.enqueue(job("3", "Notes/a.txt", 3, space = "family")))
    }

    @Test fun aNewEditSupersedesAJobThatNeverCommittedAndWaitsBehindOneThatDid() {
        val q = UploadQueue(listOf(job("1", "n.txt", 1, UploadState.UPLOADING), job("2", "n.txt", 2, UploadState.COMMITTING), job("3", "m.txt", 3)))
        val fresh = job("9", "n.txt", 9)
        assertEquals(listOf("1"), q.supersededBy(fresh))
        assertEquals("1", UploadQueue(q.all + fresh).dependsOn(fresh), "behind the earliest active job on the same path")
    }

    @Test fun runnableIsFifoAndSkipsWaitingBlockedAndDependentJobs() {
        val jobs = listOf(
            job("1", "a", 3), job("2", "b", 1), job("3", "c", 2, UploadState.BLOCKED),
            job("4", "a", 4),                                       // behind 1 (same path)
            job("5", "e", 5).copy(notBeforeMs = 9_999),             // backing off
        )
        val q = UploadQueue(jobs)
        assertEquals(listOf("2", "1"), q.runnable(100, online, limit = 5).map { it.localId })
        assertEquals(listOf("2"), q.runnable(100, online, limit = 1).map { it.localId })
        assertEquals(9_999L, q.nextWakeMs(100))
    }

    @Test fun aBlockedJobHoldsItsPathSoALaterEditDoesNotOvertakeIt() {
        val q = UploadQueue(listOf(job("1", "a", 1, UploadState.BLOCKED), job("2", "a", 2)))
        assertTrue(q.runnable(0, online).isEmpty())
    }

    @Test fun offlineOrMeteredHoldsEverything() {
        val q = UploadQueue(listOf(job("1", "a", 1)))
        assertTrue(q.runnable(0, RunConditions(online = false)).isEmpty())
        assertTrue(q.runnable(0, RunConditions(online = true, metered = true, allowMetered = false)).isEmpty())
        assertEquals(1, q.runnable(0, RunConditions(online = true, metered = true, allowMetered = true)).size)
    }

    @Test fun afterRestartEveryInFlightJobIsSafelyRewound() {
        val q = UploadQueue(listOf(job("1", "a", 1, UploadState.COMMITTING), job("2", "b", 2, UploadState.OPENING), job("3", "c", 3, UploadState.DONE)))
        assertEquals(listOf(UploadState.CHECKING, UploadState.QUEUED, UploadState.DONE), q.afterRestart().map { it.state })
        assertNull(UploadQueue(emptyList()).nextWakeMs(0))
    }

    @Test fun storeRoundTripKeepsEveryField() {
        val s = MemoryUploadStore()
        val j = job("1", "a/b.txt", 5, UploadState.UPLOADING).copy(uploadId = "u", offset = 3, offsetVerified = true, attempts = 2, lastError = "busy")
        s.save(j); assertEquals(listOf(j), s.load()); s.remove("1"); assertTrue(s.load().isEmpty())
    }
}
