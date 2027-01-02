// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.Job
import kotlinx.coroutines.launch
import kotlinx.coroutines.test.UnconfinedTestDispatcher
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

/** The observed queue follows a file while it is sent (not only when it is over), so a screen can show In invio with a rising percentage. */
@OptIn(ExperimentalCoroutinesApi::class)
class UploadProgressTest {
    @Test fun theObservedJobsShowQueuedThenSendingWithRisingOffsetThenDone() = runTest {
        val bytes = ByteArray(2_000) { it.toByte() }
        var now = 1_800_000_000_000L
        val src = object : UploadSource {
            override suspend fun read(source: String, offset: Long, max: Int): ByteArray {
                now += 300   // the transfer takes time: more than one throttle period per chunk
                return bytes.copyOfRange(offset.toInt(), minOf(bytes.size, offset.toInt() + max))
            }
        }
        val mgr = UploadManager(FakeBackend(), MemoryUploadStore(), src, { now }, chunkBytes = 256)
        mgr.start()
        mgr.enqueue("alice", "Notes", "big.bin", bytes.size.toLong(), "ref")
        val seen = ArrayList<Pair<UploadState, Long>>()
        val c: Job = launch(UnconfinedTestDispatcher(testScheduler)) { mgr.jobs.collect { l -> l.singleOrNull()?.let { seen += it.state to it.offset } } }
        mgr.drain()
        c.cancel()
        assertEquals(UploadState.QUEUED, seen.first().first)
        val sending = seen.filter { it.first == UploadState.UPLOADING }
        assertTrue(sending.size >= 3, "In invio is seen along the way: $seen")
        assertEquals(sending.map { it.second }.sorted(), sending.map { it.second })
        assertTrue(sending.map { it.second }.toSet().size >= 3, "the offset rises: $seen")
        assertEquals(UploadState.DONE, seen.last().first)
    }

    @Test fun aQueuedFileWhoseLastTryFailedForTheNetworkIsWaitingForIt() {
        val j = UploadJob("a", "alice", UploadRequest("op", "Nova/a.pdf", 100), "ref", 0, state = UploadState.QUEUED, lastError = "no_network")
        assertTrue(ShareTrack(listOf(j)).waitingForNetwork)
        assertEquals(false, ShareTrack(listOf(j.copy(lastError = null))).waitingForNetwork)
    }
}

class UploadRecoveryTest {
    @Test fun aNetworkErrorIsForgottenWhenTheServerTakesTheNextChunk() = runTest {
        var now = 1_800_000_000_000L
        val bytes = ByteArray(1_000) { it.toByte() }
        val src = object : UploadSource { override suspend fun read(source: String, offset: Long, max: Int) = bytes.copyOfRange(offset.toInt(), minOf(bytes.size, offset.toInt() + max)).also { now += 300 } }
        val fake = FakeBackend()
        val mgr = UploadManager(fake, MemoryUploadStore(), src, { now }, chunkBytes = 256)
        mgr.start()
        mgr.enqueue("alice", "Notes", "big.bin", bytes.size.toLong(), "ref")
        fake.failures.addLast(FilesError.Unreachable("down"))
        val wake = mgr.drain()
        assertTrue(ShareTrack(mgr.jobs.value).waitingForNetwork)
        now = wake ?: now
        val seen = ArrayList<Pair<Boolean, Long>>()
        val c = kotlinx.coroutines.Job()
        val job = launch(kotlinx.coroutines.test.UnconfinedTestDispatcher(testScheduler)) { mgr.jobs.collect { l -> l.singleOrNull()?.let { seen += ShareTrack(listOf(it)).waitingForNetwork to it.offset } } }
        mgr.drain(); job.cancel(); c.cancel()
        assertTrue(seen.any { it.second > 0 && !it.first }, "sending again, no longer waiting for the network: $seen")
    }

    @Test fun aFullServerIsShownAsAReasonWhileTheFileStaysQueued() {
        val j = UploadJob("a", "alice", UploadRequest("op", "Nova/a.pdf", 100), "ref", 0, state = UploadState.QUEUED, lastError = "no_space")
        val t = ShareTrack(listOf(j))
        assertEquals("no_space", t.retrying); assertEquals(false, t.waitingForNetwork); assertEquals(SharePhase.QUEUED, t.phase)
        assertEquals(null, ShareTrack(listOf(j.copy(lastError = "network"))).retrying)
    }
}
