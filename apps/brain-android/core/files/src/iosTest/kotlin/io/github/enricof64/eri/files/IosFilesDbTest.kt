// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

import io.github.enricof64.eri.store.SqlDb
import io.github.enricof64.eri.store.openIosSqlDb
import platform.Foundation.NSTemporaryDirectory
import platform.Foundation.NSUUID
import kotlin.test.AfterTest
import kotlin.test.BeforeTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** The Android `FilesDbTest` on the iOS system SQLite (the same SQL, a real file in the simulator's temp folder). */
class IosFilesDbTest {
    private lateinit var db: SqlDb
    private lateinit var path: String

    @BeforeTest fun open() {
        path = NSTemporaryDirectory().trimEnd('/') + "/files-test-" + NSUUID().UUIDString + "/eri-files.db"
        db = openIosSqlDb(path, FilesSchema)
    }

    @AfterTest fun close() = db.close()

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

    @Test fun aNewRevisionReplacesTheOldCopyAndLruSparesPinned() {
        val pins = SqlPinStore(db, "alice"); val idx = LocalFileIndex(db, "alice", pins, capBytes = 250)
        assertEquals(emptyList(), idx.record(LocalFile("alice", "i1", "1-aa", "f1", 10, 1)))
        assertEquals(listOf("f1"), idx.record(LocalFile("alice", "i1", "2-bb", "f2", 10, 2)))
        assertNull(idx.find("alice", "i1", "1-aa", 3)); assertEquals("f2", idx.find("alice", "i1", "2-bb", 3)?.file)
        pins.put(Pin("alice", "keep", "k.pdf", "1", 200, 0))
        idx.record(LocalFile("alice", "keep", "1", "fk", 200, 1))
        idx.record(LocalFile("alice", "a", "1", "fa", 100, 2))
        idx.record(LocalFile("alice", "b", "1", "fb", 100, 3))
        val gone = idx.record(LocalFile("alice", "c", "1", "fc", 100, 4))
        assertTrue("fa" in gone && "fk" !in gone, "the oldest unpinned goes, the pinned stays: $gone")
        assertEquals("fk", idx.find("alice", "keep", "1", 9)?.file)
    }

    @Test fun uploadJobsSurviveAReopenedStoreAndBelongToOneOwner() {
        val a = SqlUploadStore(db, "alice")
        val job = UploadJob("j1", "alice", UploadRequest("0190c0de-0000-4000-8000-0000000000aa", "Taxes/a.pdf", 10, createOnly = true), "file:///a", 5,
            state = UploadState.UPLOADING, uploadId = "u1", offset = 4, offsetVerified = true, commitSentAtSec = 9, blocked = BlockReason.QUOTA)
        a.save(job)
        db.close(); db = openIosSqlDb(path, FilesSchema)
        assertEquals(listOf(job), SqlUploadStore(db, "alice").load())
        assertTrue(SqlUploadStore(db, "bob").load().isEmpty())
        SqlUploadStore(db, "alice").also { it.remove("j1") }
        assertTrue(SqlUploadStore(db, "alice").load().isEmpty())
    }
}
