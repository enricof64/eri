// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

import kotlinx.coroutines.cancel
import kotlinx.coroutines.launch
import kotlinx.coroutines.test.advanceTimeBy
import kotlinx.coroutines.test.runCurrent
import kotlinx.coroutines.test.runTest
import kotlin.random.Random
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertIs
import kotlin.test.assertNotEquals
import kotlin.test.assertTrue

class UploadManagerTest {
    private val fake = FakeBackend()
    private val store = MemoryUploadStore()
    private val bytes = ByteArray(700) { it.toByte() }
    private val src = object : UploadSource {
        override suspend fun read(source: String, offset: Long, max: Int) = bytes.copyOfRange(offset.toInt(), minOf(bytes.size, offset.toInt() + max))
    }
    private var now = 1_800_000_000_000L
    private val mgr = UploadManager(fake, store, src, { now }, chunkBytes = 256)

    @Test fun opIdsAreCanonicalUuidsAndDifferent() {
        val ids = List(50) { OpIds.newId() }
        for (i in ids) assertTrue(OpIds.CANONICAL.matches(i), i)
        assertEquals(50, ids.toSet().size)
        assertEquals('4', ids[0][14]); assertTrue(ids[0][19] in "89ab")
        assertEquals(OpIds.newId(Random(1)), OpIds.newId(Random(1)))
        assertNotEquals(OpIds.newId(Random(1)), OpIds.newId(Random(2)))
    }

    @Test fun anEnqueuedFileIsUploadedAndTheFinishedCounterMoves() = runTest {
        mgr.start()
        assertIs<EnqueueResult.Queued>(mgr.enqueue("alice", "Notes", "scan.bin", bytes.size.toLong(), "ref-1", listOf("shopping.md")))
        assertEquals(1, mgr.jobs.value.size)
        assertTrue(OpIds.CANONICAL.matches(mgr.jobs.value.single().request.opId))
        assertEquals(null, mgr.drain())
        assertEquals(UploadState.DONE, mgr.jobs.value.single().state)
        assertEquals(1, mgr.finished.value)
        mgr.dismiss(mgr.jobs.value.single().localId); assertTrue(mgr.jobs.value.isEmpty())
    }

    @Test fun aDifferentSpellingOfAnExistingNameIsRefusedBeforeAnyRequest() {
        val r = mgr.enqueue("alice", "Notes", "SHOPPING.MD", 10, "ref", listOf("shopping.md"))
        assertEquals(BlockReason.NAME_COLLISION, assertIs<EnqueueResult.Rejected>(r).reason)
        assertTrue(fake.callLog.isEmpty())
    }

    @Test fun aBackoffIsReportedNotSlept() = runTest {
        mgr.enqueue("alice", "Notes", "scan.bin", bytes.size.toLong(), "ref-1")
        fake.failures.addLast(FilesError.Busy("later"))
        val wake = mgr.drain()
        assertTrue(wake != null && wake > now, "the next wake-up is a time the platform schedules: $wake")
        assertEquals(UploadState.QUEUED, mgr.jobs.value.single().state)
        now = wake
        assertEquals(null, mgr.drain())
        assertEquals(UploadState.DONE, mgr.jobs.value.single().state)
    }

    @Test fun keepBothSendsTheSameBytesUnderAFreeNameAndNeverOverwrites() = runTest {
        val blocked = UploadJob(
            "local-1", "alice", UploadRequest(opId = OpIds.newId(), path = "Notes/photo.jpg", size = bytes.size.toLong(), createOnly = true), "ref-1", now,
            state = UploadState.BLOCKED, blocked = BlockReason.CONFLICT, lastError = "error.files.stale_revision",
        )
        store.save(blocked)
        mgr.start()
        assertTrue(mgr.keepBoth("local-1", listOf("photo.jpg")))
        val j = mgr.jobs.value.single()
        assertEquals("Notes/photo (2).jpg", j.request.path)
        assertEquals("ref-1", j.source)
        assertTrue(j.request.createOnly)
        // a job that is not waiting on a name clash is left alone
        assertTrue(!mgr.keepBoth(j.localId, emptyList()))
    }

    @Test fun pumpSendsAFileQueuedFromTheSpacesListWithNoFolderOpen() = runTest {
        val pump = launch { mgr.pump(idleMs = 100) }
        mgr.enqueue("alice", "", "photo.bin", bytes.size.toLong(), "ref-1")
        advanceTimeBy(1_000)
        runCurrent()
        // it arrived on its own: counted as finished, and the finished job left the list
        assertEquals(1, mgr.finished.value)
        assertTrue(mgr.jobs.value.isEmpty())
        pump.cancel()
    }
}
