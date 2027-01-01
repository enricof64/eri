// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.desktopfiles

import io.github.enricof64.eri.files.FakeBackend
import io.github.enricof64.eri.files.FileItem
import io.github.enricof64.eri.files.FilesBackend
import io.github.enricof64.eri.files.FilesError
import java.io.File
import java.nio.file.Files
import java.util.concurrent.atomic.AtomicInteger
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertFalse
import kotlin.test.assertTrue
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineStart
import kotlinx.coroutines.async
import kotlinx.coroutines.awaitAll
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import java.util.concurrent.CancellationException

class LocalCopyFetchTest {
    private fun tmp(): File = Files.createTempDirectory("eri-desktop-localcopy").toFile().also { it.deleteOnExit() }

    /** Delays every chunk so that two callers really overlap, and counts the reads. */
    private class SlowBackend(val inner: FakeBackend, val reads: AtomicInteger, val started: CompletableDeferred<Unit> = CompletableDeferred()) : FilesBackend by inner {
        override suspend fun readContent(space: String, id: String, offset: Long, length: Long?): ByteArray {
            reads.incrementAndGet(); started.complete(Unit); delay(20)
            return inner.readContent(space, id, offset, length)
        }
    }

    private suspend fun setup(bytes: ByteArray): Pair<FakeBackend, FileItem> {
        val fake = FakeBackend()
        fake.addFile("alice", "Docs/Luna notes.bin", bytes)
        val item = fake.listFolder("alice", fake.listFolder("alice", null).items.first { it.isDir && it.name == "Docs" }.id).items.first()
        return fake to item
    }

    @Test fun concurrentCopiesOfTheSameFileShareOneDownload(): Unit = runBlocking {
        val bytes = ByteArray(3_000_000) { (it % 251).toByte() }
        val (fake, item) = setup(bytes)
        val reads = AtomicInteger()
        val backend = SlowBackend(fake, reads)
        val host = MacLocalFileHost(File(tmp(), "local"), open = {})
        val paths = (1..4).map { async(kotlinx.coroutines.Dispatchers.Default) { host.fetch(backend, "alice", item) {} } }.awaitAll()
        assertEquals(1, paths.toSet().size)
        assertTrue(bytes.contentEquals(File(paths.first()).readBytes()))
        assertEquals(3, reads.get(), "3 chunks of 1 MiB, read once: the others reuse the finished copy")
    }

    @Test fun aFailedRenameIsAnErrorTheCallerCanHandleNotAnIllegalState(): Unit = runBlocking {
        val (fake, item) = setup(ByteArray(10) { 7 })
        val root = File(tmp(), "local")
        val host = MacLocalFileHost(root, open = {})
        // a folder (not empty) stands where the copy should go
        val base = File(root, "alice_${item.id.map { if (it.isLetterOrDigit() || it == '-') it else '_' }.joinToString("")}_${item.etag.map { if (it.isLetterOrDigit() || it == '-') it else '_' }.joinToString("")}")
        val blocker = File(base, MacLocalFileHost.leaf(item.name)).apply { mkdirs(); File(this, "x").writeText("x") }
        assertTrue(blocker.isDirectory)
        assertFailsWith<FilesError> { host.fetch(fake, "alice", item) {} }
    }

    @Test fun aCancelledDownloadLeavesNoPartAndRethrows(): Unit = runBlocking {
        val (fake, item) = setup(ByteArray(3_000_000))
        val backend = SlowBackend(fake, AtomicInteger())
        val root = File(tmp(), "local")
        val host = MacLocalFileHost(root, open = {})
        val job = launch(kotlinx.coroutines.Dispatchers.Default, start = CoroutineStart.UNDISPATCHED) {
            runCatching { host.fetch(backend, "alice", item) {} }.onFailure { if (it is CancellationException) throw it }
        }
        backend.started.await()
        job.cancel()
        job.join()
        assertTrue(job.isCancelled)
        assertFalse(root.walkTopDown().any { it.name == ".part" }, "no partial file is left behind")
    }
}
