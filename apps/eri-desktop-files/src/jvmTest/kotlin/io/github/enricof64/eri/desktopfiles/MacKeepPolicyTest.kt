// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.desktopfiles

import io.github.enricof64.eri.files.FakeBackend
import io.github.enricof64.eri.files.FileItem
import io.github.enricof64.eri.files.FilesSchema
import io.github.enricof64.eri.files.LocalFileIndex
import io.github.enricof64.eri.files.MemoryPinStore
import io.github.enricof64.eri.files.Pin
import io.github.enricof64.eri.store.SqlDb
import io.github.enricof64.eri.store.openMacSqlDb
import java.io.File
import java.nio.file.Files
import kotlin.test.AfterTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue
import kotlinx.coroutines.runBlocking

/** The Mac keeps opened files by the shared index: days since the last use, the quota, and pins that are never removed. */
class MacKeepPolicyTest {
    private val day = 24L * 60 * 60 * 1000
    private val root: File = Files.createTempDirectory("eri-desktop-keep").toFile()
    private val db: SqlDb = openMacSqlDb(File(root, "t.db").path, FilesSchema)
    private val pins = MemoryPinStore()
    private var now = 1_800_000_000_000L
    private val fake = FakeBackend()

    @AfterTest fun close() { db.close(); root.deleteRecursively() }

    /** The file's own date is the real clock's: pin it to the test clock so the tests do not depend on today's date. */
    private fun stamp(path: String, at: Long = now): String = path.also { File(it).setLastModified(at) }

    private fun index(cap: Long = LocalFileIndex.DEFAULT_CAP) = LocalFileIndex(db, "mac", pins, cap)
    private fun host(ix: LocalFileIndex) = MacLocalFileHost(File(root, "local"), open = {}, index = ix, nowMs = { now })

    private suspend fun item(name: String, size: Int = 2_000): FileItem {
        fake.addFile("alice", "Docs/$name", ByteArray(size) { 3 })
        val docs = fake.listFolder("alice", null).items.first { it.isDir && it.name == "Docs" }
        return fake.listFolder("alice", docs.id).items.first { it.name == name }
    }

    @Test fun aCopyNotUsedForTheChosenDaysGoesAndStaysInTheCloud(): Unit = runBlocking {
        val ix = index(); val h = host(ix)
        val a = item("a.bin")
        val path = stamp(h.fetch(fake, "alice", a) {})
        val preview = File(path).parentFile.parentFile.resolve(File(path).parentFile.name + ".preview.pdf").apply { writeText("pdf") }
        now += 6 * day
        h.sweep(ix, now)
        assertTrue(File(path).isFile, "6 days of 7: still there")
        now += 2 * day
        h.sweep(ix, now)
        assertFalse(File(path).exists(), "8 days since the last use: removed from this Mac")
        assertFalse(File(path).parentFile.exists(), "the whole folder of the copy goes")
        assertFalse(preview.exists(), "and the preview next to it")
        // the file is still on the server: opening it again just downloads it
        assertTrue(File(h.fetch(fake, "alice", a) {}).isFile)
    }

    @Test fun aCopyEditedInAnotherAppCountsAsUsedByItsFileDate(): Unit = runBlocking {
        val ix = index(); val h = host(ix)
        val edited = stamp(h.fetch(fake, "alice", item("e.bin")) {})
        val untouched = stamp(h.fetch(fake, "alice", item("u.bin")) {})
        now += 8 * day
        File(edited).setLastModified(now - 2 * day)   // changed elsewhere two days ago; last opened here 8 days ago
        h.sweep(ix, now)
        assertTrue(File(edited).isFile, "the later file date wins over the last open")
        assertFalse(File(untouched).exists())
    }

    @Test fun usingACopyRestartsItsClock(): Unit = runBlocking {
        val ix = index(); val h = host(ix)
        val a = item("a.bin")
        val path = stamp(h.fetch(fake, "alice", a) {})
        now += 6 * day
        h.fetch(fake, "alice", a) {}   // opened again
        now += 6 * day
        h.sweep(ix, now)
        assertTrue(File(path).isFile, "12 days after the first open, 6 after the last")
    }

    @Test fun aPinnedFileIsNeverRemovedByTimeOrByQuota(): Unit = runBlocking {
        val ix = index(cap = 1_000); val h = host(ix)
        val a = item("a.bin", 2_000)
        val path = stamp(h.fetch(fake, "alice", a) {})
        pins.put(Pin("alice", a.id, "Docs/a.bin", a.etag, a.size, now))
        ix.keep.days = 1
        now += 400 * day
        h.sweep(ix, now)
        assertTrue(File(path).isFile)
    }

    @Test fun aPinnedCopyFromBeforeTheIndexIsKeptToo(): Unit = runBlocking {
        val ix = index(); val h = host(ix)
        val a = item("a.bin")
        // a folder of the old layout, not in the index, old, but its item is pinned
        val old = File(root, "local/alice_${a.id.map { if (it.isLetterOrDigit() || it == '-') it else '_' }.joinToString("")}_oldrev/x.bin")
            .apply { parentFile.mkdirs(); writeText("x"); setLastModified(now - 90 * day); parentFile.setLastModified(now - 90 * day) }
        val loose = File(root, "local/zzz_1_e/y.bin").apply { parentFile.mkdirs(); writeText("y"); setLastModified(now - 90 * day); parentFile.setLastModified(now - 90 * day) }
        pins.put(Pin("alice", a.id, "Docs/a.bin", a.etag, a.size, now))
        h.sweep(ix, now)
        assertTrue(old.exists(), "a pinned item's old copy stays")
        assertFalse(loose.exists(), "an unknown old folder goes")
    }

    @Test fun alwaysMeansOnlyTheQuotaApplies(): Unit = runBlocking {
        val ix = index().also { it.keep.days = 0 }; val h = host(ix)
        val path = h.fetch(fake, "alice", item("a.bin")) {}
        now += 400 * day
        h.sweep(ix, now)
        assertTrue(File(path).isFile)
    }

    @Test fun theQuotaRemovesTheLeastRecentlyUsedFirst(): Unit = runBlocking {
        val ix = index(cap = 3_000); val h = host(ix)
        val a = item("a.bin", 2_000); val b = item("b.bin", 2_000)
        val pa = stamp(h.fetch(fake, "alice", a) {})
        now += 1_000
        val pb = stamp(h.fetch(fake, "alice", b) {})   // 4000 > 3000: the older one goes
        assertFalse(File(pa).exists()); assertTrue(File(pb).isFile)
    }

    @Test fun aCopyMadeBeforeTheIndexIsAdoptedWhenOpened(): Unit = runBlocking {
        val ix = index(); val h = host(ix)
        val a = item("a.bin", 2_000)
        val path = stamp(h.fetch(fake, "alice", a) {})
        db.execute("DELETE FROM local_file")   // as if the copy had never been indexed
        assertEquals(path, h.fetch(fake, "alice", a) {})
        assertTrue(ix.knownFiles().isNotEmpty(), "it is in the index now, so the clock and the quota cover it")
    }

    @Test fun forgetDropsTheIndexRowToo(): Unit = runBlocking {
        val ix = index(); val h = host(ix)
        val a = item("a.bin")
        h.fetch(fake, "alice", a) {}
        h.forget("alice", a.id)
        assertTrue(ix.knownFiles().isEmpty())
    }

    @Test fun theAccountIdentityIsThePersonNotTheToken() {
        assertEquals(personKey("https://files.example.test/", "nova"), personKey("https://files.example.test", "nova"))
        assertFalse(personKey("https://files.example.test", "nova") == personKey("https://files.example.test", "luna"))
        assertFalse(personKey("https://files.example.test", "nova") == personKey("https://files2.example.test", "nova"))
        assertFalse("nova" in personKey("https://files.example.test", "nova"), "only a hash is stored")
    }

    @Test fun theQueueIsCountedForTheSignOutQuestionAndTheWipeKeepsThePickedFiles(): Unit = runBlocking {
        val mine = File(root, "Documents/plan.txt").apply { parentFile.mkdirs(); writeText("x") }
        val uploads = io.github.enricof64.eri.files.SqlUploadStore(db, "mac")
        uploads.save(io.github.enricof64.eri.files.UploadJob("j1", "mac", io.github.enricof64.eri.files.UploadRequest("0190c0de-0000-4000-8000-0000000000aa", "plan.txt", 1), mine.path, 1))
        assertEquals(1, uploads.load().count { it.active })
        val wiped = io.github.enricof64.eri.files.FilesOwnerData.wipe(db, "mac")
        assertEquals(listOf(mine.path), wiped.uploadSources)
        assertTrue(mine.isFile, "the wipe lists the source but the Mac never deletes a file the person picked")
    }
}
