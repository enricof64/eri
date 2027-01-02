// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import android.content.ActivityNotFoundException
import android.content.Context
import android.content.ContextWrapper
import android.content.Intent
import io.github.enricof64.eri.files.FakeBackend
import io.github.enricof64.eri.files.FileItem
import io.github.enricof64.eri.files.FilesBackend
import io.github.enricof64.eri.files.FilesError
import io.github.enricof64.eri.files.FilesSchema
import io.github.enricof64.eri.files.LocalFile
import io.github.enricof64.eri.files.LocalFileIndex
import io.github.enricof64.eri.files.MemoryPinStore
import io.github.enricof64.eri.files.Pin
import io.github.enricof64.eri.store.SqlDb
import io.github.enricof64.eri.store.openAndroidSqlDb
import java.io.File
import java.nio.file.Files
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertFalse
import kotlin.test.assertNotNull
import kotlin.test.assertTrue
import kotlinx.coroutines.runBlocking
import org.junit.After
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.annotation.Config

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [34])
class LocalCopyStoreTest {
    private lateinit var db: SqlDb
    private val pins = MemoryPinStore()
    private lateinit var cache: File
    private lateinit var pinned: File
    private lateinit var store: LocalCopyStore

    @Before fun open() {
        db = openAndroidSqlDb(RuntimeEnvironment.getApplication(), "local-copy-${System.nanoTime()}.db", FilesSchema)
        val root = Files.createTempDirectory("eri-store").toFile().also { it.deleteOnExit() }
        cache = File(root, "cache").also { it.mkdirs() }; pinned = File(root, "files").also { it.mkdirs() }
        store = LocalCopyStore(cache, pinned)
    }
    @After fun close() = db.close()

    private fun index(cap: Long = LocalFileIndex.DEFAULT_CAP) = LocalFileIndex(db, "alice", pins, cap)
    private fun item(size: Int, id: String = "i1", etag: String = "1-aa") = FileItem(id = id, name = "a.bin", size = size.toLong(), etag = etag)

    /** A backend that serves [data] for any item (the rest of the contract comes from the fake). */
    private fun serving(data: ByteArray, chunkLimit: Int = Int.MAX_VALUE, error: Throwable? = null): FilesBackend = object : FilesBackend by FakeBackend() {
        override suspend fun readContent(space: String, id: String, offset: Long, length: Long?): ByteArray {
            error?.let { throw it }
            val end = minOf(data.size.toLong(), offset + minOf(length ?: Long.MAX_VALUE, chunkLimit.toLong())).toInt()
            return data.copyOfRange(offset.toInt().coerceAtMost(data.size), end)
        }
        override suspend fun readContentOf(space: String, id: String, etag: String, offset: Long, length: Long?): ByteArray = readContent(space, id, offset, length)
    }

    private fun fetch(b: FilesBackend, i: LocalFileIndex, it: FileItem, name: String = "n1") =
        runBlocking { fetchLocalCopy(store, i, b, "alice", it, name, { 1L }) {} }

    @Test fun bytesThatDoNotMatchTheServersHashAreNeverKeptAsACopy() {
        val data = ByteArray(40) { it.toByte() }
        val wrong = FileItem(id = "i1", name = "a.bin", size = 40, etag = "1-aa", hash = "0".repeat(64))
        val e = assertFailsWith<FilesError.HashMismatch> { fetch(serving(data), index(), wrong) }
        assertEquals("hash_mismatch", e.code)
        assertFalse(File(cache, "n1").exists()); assertFalse(File(cache, "n1.part").exists())
        assertEquals(null, index().find("alice", "i1", "1-aa", 1L))
    }

    @Test fun bytesThatMatchTheHashBecomeTheCopy() {
        val data = ByteArray(40) { it.toByte() }
        val ok = FileItem(id = "i1", name = "a.bin", size = 40, etag = "1-aa", hash = io.github.enricof64.eri.files.Blake3().also { it.update(data) }.hexDigest())
        assertTrue(fetch(serving(data), index(), ok).readBytes().contentEquals(data))
    }

    @Test fun aPieceOfAnotherRevisionStopsTheDownloadAndDropsThePartial() {
        val data = ByteArray(40) { it.toByte() }
        val changed = object : FilesBackend by serving(data) {
            override suspend fun readContentOf(space: String, id: String, etag: String, offset: Long, length: Long?): ByteArray =
                throw FilesError.Stale(null, "the file changed")
        }
        assertFailsWith<FilesError.Stale> { fetch(changed, index(), item(40)) }
        assertFalse(File(cache, "n1.part").exists())
    }

    @Test fun aFileAboveTheCapIsKeptAndExists() {
        val data = ByteArray(50) { it.toByte() }
        val f = fetch(serving(data), index(cap = 10), item(50))
        assertTrue(f.isFile); assertEquals(50L, f.length())
        assertTrue(f.readBytes().contentEquals(data))
    }

    @Test fun aWriteThatFailsIsATypedErrorAndLeavesNoPartial() {
        // the .part path is a folder: the open of the file fails like a full disk would
        File(cache, "n1.part").let { it.mkdirs(); File(it, "x").writeText("x") }
        val e = assertFailsWith<FilesError.LocalCopy> { fetch(serving(ByteArray(8)), index(), item(8)) }
        assertEquals("local_copy", e.code)
        assertFalse(File(cache, "n1").exists())
    }

    @Test fun aShortDownloadIsATypedError() {
        assertFailsWith<FilesError.LocalCopy> { fetch(serving(ByteArray(4)), index(), item(8)) }
        assertFalse(File(cache, "n1").exists())
    }

    @Test fun aBackendErrorKeepsItsType() {
        assertFailsWith<FilesError.Unreachable> { fetch(serving(ByteArray(0), error = FilesError.Unreachable("off")), index(), item(8)) }
    }

    @Test fun anIndexErrorBecomesATypedErrorToo() {
        // what a storage error of the index looks like from here: an unchecked exception out of the pin or row lookup
        val broken = object : io.github.enricof64.eri.files.PinStore by MemoryPinStore() {
            override fun all(): List<Pin> = throw IllegalStateException("database or disk is full")
        }
        val e = assertFailsWith<FilesError> { fetch(serving(ByteArray(8)), LocalFileIndex(db, "alice", broken), item(8)) }
        assertEquals("local_copy", e.code)
    }

    @Test fun aPinnedItemIsKeptInStorageTheSystemDoesNotEmpty() {
        pins.put(Pin("alice", "i1", "a.bin", "1-aa", 8, 0))
        val f = fetch(serving(ByteArray(8)), index(), item(8))
        assertEquals(pinned.canonicalPath, f.parentFile!!.canonicalPath)
        assertFalse(File(cache, "n1").exists())
        // a later call finds that copy again
        assertEquals(f.canonicalPath, fetch(serving(ByteArray(0), error = FilesError.Unreachable("off")), index(), item(8)).canonicalPath)
    }

    @Test fun anUnpinnedItemStaysInTheCache() {
        assertEquals(cache.canonicalPath, fetch(serving(ByteArray(8)), index(), item(8)).parentFile!!.canonicalPath)
    }

    @Test fun aCacheCopyOfAnItemPinnedLaterMovesOnTheNextUse() {
        val idx = index()
        fetch(serving(ByteArray(8)), idx, item(8))
        pins.put(Pin("alice", "i1", "a.bin", "1-aa", 8, 0))
        val f = fetch(serving(ByteArray(0), error = FilesError.Unreachable("off")), idx, item(8))
        assertEquals(pinned.canonicalPath, f.parentFile!!.canonicalPath)
        assertFalse(File(cache, "n1").exists())
    }

    @Test fun migrationMovesTheCopiesOfPinsOutOfTheCache() {
        File(cache, "old1").writeBytes(ByteArray(3)); File(cache, "gone").let { }
        store.migrate(listOf("old1", "missing"))
        assertTrue(File(pinned, "old1").isFile); assertFalse(File(cache, "old1").exists())
        assertNotNull(store.resolve("old1"))
        store.delete("old1")
        assertEquals(null, store.resolve("old1"))
    }

    @Test fun onlyStoreFilesAreOwned() {
        assertTrue(store.owns(File(pinned, "x"))); assertTrue(store.owns(File(cache, "x")))
        assertFalse(store.owns(File(cache, "../x")))
    }

    @Test fun openWithNothingToOpenItIsATypedErrorNotACrash() {
        val app = RuntimeEnvironment.getApplication()
        val ctx = object : ContextWrapper(app) {
            override fun getApplicationContext(): Context = this
            override fun startActivity(intent: Intent) = throw ActivityNotFoundException("none")
        }
        val host = AndroidLocalFileHost(ctx, index())
        val f = File(File(app.cacheDir, "eri-files").also { it.mkdirs() }, "h.bin").also { it.writeBytes(ByteArray(2)) }
        val e = assertFailsWith<FilesError.NoApp> { host.openWith(f.absolutePath, "h.bin") }
        assertEquals("no_app", e.code)
    }

    // ---- opened copies live in app storage the system does not empty; what older versions left in the cache moves there

    @Test fun whatOlderVersionsLeftInTheCacheMovesToAppStorageOnce() {
        val opened = File(cache.parentFile, "opened").also { it.mkdirs() }
        val legacy = File(cache.parentFile, "legacy").also { it.mkdirs() }
        val st = LocalCopyStore(opened, pinned, legacyDir = legacy)
        File(legacy, "copy1").writeText("data"); File(legacy, "copy2.part").writeText("half"); File(legacy, "x.preview.pdf").writeText("pdf")
        assertEquals(1, st.migrateLegacy())
        assertTrue(File(opened, "copy1").isFile); assertFalse(File(legacy, "copy1").exists())
        assertTrue(File(legacy, "copy2.part").exists() && File(legacy, "x.preview.pdf").exists(), "partial downloads and previews are not moved")
        assertEquals(File(opened, "copy1").canonicalPath, st.resolve("copy1")?.canonicalPath)
        assertEquals(0, st.migrateLegacy(), "a second run moves nothing")
    }

    @Test fun aCopyStillInTheLegacyFolderIsFoundAndOwned() {
        val opened = File(cache.parentFile, "opened2").also { it.mkdirs() }
        val legacy = File(cache.parentFile, "legacy2").also { it.mkdirs() }
        val st = LocalCopyStore(opened, pinned, legacyDir = legacy)
        val f = File(legacy, "c").also { it.writeText("x") }
        assertEquals(f.canonicalPath, st.resolve("c")?.canonicalPath)
        assertTrue(st.owns(f))
        st.delete("c"); assertFalse(f.exists())
    }

    @Test fun aSweepRemovesTheExpiredCopyFileFromAppStorageButNotAPinnedOne() {
        val idx = index()
        val a = fetch(serving(ByteArray(8)), idx, item(8, id = "a"), name = "na")
        pins.put(Pin("alice", "b", "b.bin", "1-aa", 8, 0))
        val b = fetch(serving(ByteArray(8)), idx, item(8, id = "b"), name = "nb")
        idx.sweep(LocalFileIndex.DAY_MS * 30).forEach { store.delete(it) }   // the copies were last used at t=1ms
        assertFalse(a.exists(), "unpinned and unused for 30 days")
        assertTrue(b.exists(), "pinned")
    }
}
