// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

import io.github.enricof64.eri.store.SqlDb
import io.github.enricof64.eri.store.openAndroidSqlDb
import org.junit.After
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.annotation.Config
import kotlin.test.assertEquals
import kotlin.test.assertNull
import kotlin.test.assertTrue

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [34])
class FilesDbTest {
    private lateinit var db: SqlDb

    @Before fun open() { db = openAndroidSqlDb(RuntimeEnvironment.getApplication(), "files-test-${System.nanoTime()}.db", FilesSchema) }
    @After fun close() = db.close()

    @Test fun cacheRoundTripAndKeysAreSeparate() {
        val c = SqlFilesCache(db)
        c.put("alice|native|spaces", CachedEntry("[1]", 10)); c.put("bob|native|spaces", CachedEntry("[2]", 20))
        assertEquals("[1]", c.get("alice|native|spaces")?.json)
        c.put("alice|native|spaces", CachedEntry("[3]", 30))
        assertEquals(CachedEntry("[3]", 30), c.get("alice|native|spaces"))
        c.remove("alice|native|spaces"); assertNull(c.get("alice|native|spaces"))
        assertEquals("[2]", c.get("bob|native|spaces")?.json)
        c.clear(); assertNull(c.get("bob|native|spaces"))
    }

    @Test fun pinsBelongToOneOwner() {
        val a = SqlPinStore(db, "alice"); val b = SqlPinStore(db, "bob")
        a.put(Pin("alice", "i1", "Taxes/Tax.pdf", "3-ab", 100, 5))
        assertEquals(1, a.all().size); assertTrue(b.all().isEmpty())
        a.put(Pin("alice", "i1", "Taxes/Tax.pdf", "4-cd", 120, 6))
        assertEquals("4-cd", a.all().single().etag)
        a.remove("alice", "i1"); assertTrue(a.all().isEmpty())
    }

    @Test fun aNewRevisionReplacesTheOldCopy() {
        val pins = SqlPinStore(db, "alice"); val idx = LocalFileIndex(db, "alice", pins, capBytes = 1000)
        assertEquals(emptyList(), idx.record(LocalFile("alice", "i1", "1-aa", "f1", 100, 1)))
        assertEquals(listOf("f1"), idx.record(LocalFile("alice", "i1", "2-bb", "f2", 100, 2)))
        assertNull(idx.find("alice", "i1", "1-aa", 3)); assertEquals("f2", idx.find("alice", "i1", "2-bb", 3)?.file)
    }

    @Test fun lruEvictsUnpinnedOldestFirstAndNeverPinned() {
        val pins = SqlPinStore(db, "alice"); val idx = LocalFileIndex(db, "alice", pins, capBytes = 250)
        pins.put(Pin("alice", "keep", "k.pdf", "1", 200, 0))
        idx.record(LocalFile("alice", "keep", "1", "fk", 200, 1))
        idx.record(LocalFile("alice", "a", "1", "fa", 100, 2))
        idx.record(LocalFile("alice", "b", "1", "fb", 100, 3))
        val gone = idx.record(LocalFile("alice", "c", "1", "fc", 100, 4))
        assertEquals(listOf("fa"), gone, "unpinned total 300 > 250: the oldest unpinned goes, the pinned stays")
        assertEquals("fk", idx.find("alice", "keep", "1", 9)?.file)
        assertEquals(listOf("fk"), idx.forget("alice", "keep"))
    }

    @Test fun uploadJobsSurviveAReopenedStoreAndBelongToOneOwner() {
        val a = SqlUploadStore(db, "alice"); val b = SqlUploadStore(db, "bob")
        val job = UploadJob("j1", "alice", UploadRequest("0190c0de-0000-4000-8000-0000000000aa", "Taxes/a.pdf", 10, createOnly = true), "file:///a", 5,
            state = UploadState.UPLOADING, uploadId = "u1", offset = 4, offsetVerified = true, commitSentAtSec = 9, blocked = BlockReason.QUOTA)
        a.save(job)
        assertEquals(listOf(job), SqlUploadStore(db, "alice").load())
        assertTrue(b.load().isEmpty())
        a.save(job.copy(offset = 8)); assertEquals(8, a.load().single().offset)
        a.remove("j1"); assertTrue(a.load().isEmpty())
    }

    @Test fun androidNormaliserMatchesTheServerRule() {
        assertTrue(FilesNames.collide("café.md", "café.md", AndroidNameNormalizer))
        assertTrue(!FilesNames.collide("Straße", "STRASSE", AndroidNameNormalizer))
    }
}
