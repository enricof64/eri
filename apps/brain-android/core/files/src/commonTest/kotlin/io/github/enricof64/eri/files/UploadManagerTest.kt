// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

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
}
