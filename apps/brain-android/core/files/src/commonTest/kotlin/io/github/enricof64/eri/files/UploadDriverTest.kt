// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertContentEquals
import kotlin.test.assertEquals
import kotlin.test.assertIs
import kotlin.test.assertTrue

/** The production [UploadDriver] over the [FakeBackend]: chunks, a lost commit answer, a restart in the middle. */
class UploadDriverTest {
    private val fake = FakeBackend()
    private val store = MemoryUploadStore()
    private val bytes = ByteArray(1000) { (it % 251).toByte() }
    private val src = object : UploadSource {
        override suspend fun read(source: String, offset: Long, max: Int) = bytes.copyOfRange(offset.toInt(), minOf(bytes.size, offset.toInt() + max))
    }
    private var now = 1_800_000_000_000L
    private fun driver(b: FilesBackend = fake) = UploadDriver(b, store, src, { now }, chunkBytes = 300)
    private val opId = "0190c0de-0000-4000-8000-0000000000b1"
    private fun enqueue(path: String = "Notes/scan.bin") = store.save(UploadJob("j1", "alice", UploadRequest(opId, path, bytes.size.toLong(), createOnly = true), "src", 1))

    /** Runs the job to the end, moving the injected clock over the backoff waits (a real worker is woken at that time). */
    private suspend fun runThrough(d: UploadDriver, id: String = "j1"): UploadDriver.Step {
        while (true) when (val s = d.run(id)) {
            is UploadDriver.Step.Waiting -> now = s.untilMs
            else -> return s
        }
    }

    private suspend fun contentOf(path: String): ByteArray {
        var parent: String? = null
        var item: FileItem? = null
        for (p in FilePath.split(path)) { item = fake.listFolder("alice", parent).items.first { it.name == p }; parent = item.id }
        return fake.readContent("alice", item!!.id)
    }

    @Test fun anUploadInChunksEndsDoneWithTheRightBytes() = runTest {
        enqueue()
        assertEquals(UploadDriver.Step.Idle, driver().run("j1"))
        assertEquals(UploadState.DONE, store.load().single().state)
        assertContentEquals(bytes, contentOf("Notes/scan.bin"))
        assertEquals(4, fake.callLog.count { it == "appendUpload" }, "1000 bytes in chunks of 300")
    }

    @Test fun aCommitWhoseAnswerWasLostIsFoundAppliedAndNotRepeated() = runTest {
        enqueue()
        fake.loseNextCommitAnswer = true
        assertEquals(UploadDriver.Step.Idle, runThrough(driver()))
        assertEquals(UploadState.DONE, store.load().single().state)
        assertEquals(1, fake.callLog.count { it == "commitUpload" })
        assertTrue(fake.callLog.contains("opStatus"))
    }

    @Test fun aProcessThatDiesBetweenChunksResumesFromTheServersOffset() = runTest {
        enqueue()
        val d1 = driver()
        repeat(3) { assertEquals(UploadDriver.Step.Progressed, d1.step("j1")) } // open, 2 chunks
        // a new process: the in-memory state is gone, the store and the server remain
        val d2 = driver(); d2.afterRestart()
        assertEquals(UploadDriver.Step.Idle, d2.run("j1"))
        assertEquals(UploadState.DONE, store.load().single().state)
        assertContentEquals(bytes, contentOf("Notes/scan.bin"))
        assertTrue(fake.callLog.contains("uploadOffset"), "the offset is asked, never assumed")
    }

    @Test fun aNameThatExistsBlocksForAPerson() = runTest {
        enqueue("Notes/shopping.md")
        assertEquals(UploadDriver.Step.Idle, driver().run("j1"))
        val j = store.load().single()
        assertEquals(UploadState.BLOCKED, j.state); assertEquals(BlockReason.NAME_COLLISION, j.blocked)
    }

    @Test fun aGoneSourceBlocksInsteadOfLoopingForever() = runTest {
        enqueue()
        val gone = object : UploadSource { override suspend fun read(source: String, offset: Long, max: Int) = ByteArray(0) }
        val d = UploadDriver(fake, store, gone, { now }, 300)
        assertIs<UploadDriver.Step>(d.run("j1"))
        assertEquals(UploadState.BLOCKED, store.load().single().state)
    }

    @Test fun cancelDropsTheSessionButNeverAnInDoubtCommit() = runTest {
        enqueue()
        val d = driver()
        repeat(2) { d.step("j1") }
        d.cancel("j1")
        assertEquals(UploadState.CANCELLED, store.load().single().state)
        assertTrue(fake.callLog.contains("abortUpload"))
        store.save(store.load().single().copy(state = UploadState.CHECKING))
        d.cancel("j1")
        assertEquals(UploadState.CHECKING, store.load().single().state)
    }

    // ---- the content hash ----

    private fun sentHash() = store.load().single().request.hash

    @Test fun theHashOfTheContentIsSentAndTheServerChecksIt() = runTest {
        enqueue()
        assertEquals(UploadDriver.Step.Idle, driver().run("j1"))
        assertEquals(UploadState.DONE, store.load().single().state)
        assertEquals(Blake3.hex(Blake3.hash(bytes)), sentHash())
        assertContentEquals(bytes, contentOf("Notes/scan.bin"))
    }

    @Test fun bytesThatAreNotTheDeclaredOnesAreRefusedEvenWithTheRightSize() = runTest {
        enqueue()
        var served = bytes
        val moving = object : UploadSource {
            override suspend fun read(source: String, offset: Long, max: Int) = served.copyOfRange(offset.toInt(), minOf(served.size, offset.toInt() + max))
        }
        val d = UploadDriver(fake, store, moving, { now }, 300)
        assertEquals(UploadDriver.Step.Progressed, d.step("j1")) // hashed and opened
        served = ByteArray(bytes.size) { 9 }                     // the file changed before the chunks went: same length, other bytes
        runThrough(d)
        val j = store.load().single()
        assertEquals(UploadState.BLOCKED, j.state)
        assertEquals(BlockReason.GAVE_UP, j.blocked)
        assertTrue(fake.callLog.contains("commitUpload"))
        assertTrue(runCatching { contentOf("Notes/scan.bin") }.isFailure, "nothing was written")
    }

    @Test fun aServerThatDoesNotKnowTheHashStillGetsTheFile() = runTest {
        enqueue()
        fake.rejectHash = true
        assertEquals(UploadDriver.Step.Idle, runThrough(driver()))
        val j = store.load().single()
        assertEquals(UploadState.DONE, j.state)
        assertEquals(null, j.request.hash)
        assertTrue(j.hashSkipped)
        assertContentEquals(bytes, contentOf("Notes/scan.bin"))
        assertEquals(2, fake.callLog.count { it == "openUpload" }, "once with the hash, once without")
    }

    @Test fun theHashIsChosenOnceAndSurvivesARestart() = runTest {
        enqueue()
        val d1 = driver()
        assertEquals(UploadDriver.Step.Progressed, d1.step("j1"))
        val first = sentHash()
        assertEquals(Blake3.hex(Blake3.hash(bytes)), first)
        val d2 = driver(); d2.afterRestart()
        assertEquals(UploadDriver.Step.Idle, runThrough(d2))
        assertEquals(first, sentHash())
        assertEquals(UploadState.DONE, store.load().single().state)
        assertEquals(1, fake.callLog.count { it == "openUpload" })
    }

    @Test fun aSourceThatIsGoneIsFoundWhileHashingBeforeAnyRequest() = runTest {
        enqueue()
        val gone = object : UploadSource { override suspend fun read(source: String, offset: Long, max: Int) = ByteArray(0) }
        UploadDriver(fake, store, gone, { now }, 300).run("j1")
        assertEquals(UploadState.BLOCKED, store.load().single().state)
        assertTrue(!fake.callLog.contains("openUpload"))
    }

    @Test fun anEmptyFileHasTheHashOfNothing() = runTest {
        store.save(UploadJob("j1", "alice", UploadRequest(opId, "Notes/empty.txt", 0, createOnly = true), "src", 1))
        assertEquals(UploadDriver.Step.Idle, runThrough(driver()))
        assertEquals(UploadState.DONE, store.load().single().state)
        assertEquals("af1349b9f5f9a1a6a0404dea36dcc9499bcb25c9adc112b7cc9a93cae41f3262", sentHash())
    }

    @Test fun hashingCanBeTurnedOff() = runTest {
        enqueue()
        UploadDriver(fake, store, src, { now }, 300, hashContent = false).run("j1")
        assertEquals(UploadState.DONE, store.load().single().state)
        assertEquals(null, sentHash())
    }
}
