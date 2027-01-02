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
import kotlin.test.assertFailsWith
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

    @Test fun wipingAnOwnerRemovesAllItsRowsAndOnlyThose() {
        for (o in listOf("alice", "bob")) {
            SqlFilesCache(db).put("$o|native|spaces", CachedEntry("[1]", 1))
            val pins = SqlPinStore(db, o)
            pins.put(Pin(o, "i1", "a.pdf", "1-aa", 10, 5))
            LocalFileIndex(db, o, pins).record(LocalFile(o, "i1", "1-aa", "$o-copy", 10, 5))
            SqlUploadStore(db, o).save(UploadJob("j-$o", o, UploadRequest("0190c0de-0000-4000-8000-0000000000aa", "a.txt", 1), "file:/x/$o/data", 1))
        }
        val wiped = FilesOwnerData.wipe(db, "alice")
        assertEquals(listOf("alice-copy"), wiped.localCopies)
        assertEquals(listOf("file:/x/alice/data"), wiped.uploadSources)
        assertNull(SqlFilesCache(db).get("alice|native|spaces"))
        assertTrue(SqlPinStore(db, "alice").all().isEmpty())
        assertTrue(SqlUploadStore(db, "alice").load().isEmpty())
        assertNull(LocalFileIndex(db, "alice", SqlPinStore(db, "alice")).find("alice", "i1", "1-aa", 9))
        // bob keeps everything
        assertEquals("[1]", SqlFilesCache(db).get("bob|native|spaces")?.json)
        assertEquals(1, SqlPinStore(db, "bob").all().size)
        assertEquals(1, SqlUploadStore(db, "bob").load().size)
        assertEquals("bob-copy", LocalFileIndex(db, "bob", SqlPinStore(db, "bob")).find("bob", "i1", "1-aa", 9)?.file)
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

    @Test fun aCopyOfAnyRevisionIsFoundForTheOfflineFallbackAndCountsAsUsed() {
        val idx = LocalFileIndex(db, "alice", SqlPinStore(db, "alice"), capBytes = 1000)
        idx.record(LocalFile("alice", "i1", "1-aa", "f1", 100, 1))
        assertNull(idx.find("alice", "i1", "2-bb", 5), "the exact lookup does not return another revision")
        val any = idx.findAny("alice", "i1", 7)
        assertEquals("f1", any?.file); assertEquals(7, any?.lastUsedMs)
        assertNull(idx.findAny("alice", "other", 7)); assertNull(idx.findAny("bob", "i1", 7))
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

    /** An S1 install has a version 1 file with pins and no `upload_job`: opening it with S2 must add the table and keep the pins. */
    @Test fun aVersion1DatabaseGainsTheUploadTableAndKeepsItsPins() {
        val name = "files-v1-${System.nanoTime()}.db"
        val v1 = object : io.github.enricof64.eri.store.DbSchema {
            override val version = 1
            override fun create(db: SqlDb) {
                db.execute("CREATE TABLE cache (key TEXT PRIMARY KEY NOT NULL, json TEXT NOT NULL, saved_at INTEGER NOT NULL)")
                db.execute("CREATE TABLE pin (owner TEXT NOT NULL, space TEXT NOT NULL, item_id TEXT NOT NULL, path TEXT NOT NULL, etag TEXT NOT NULL, size INTEGER NOT NULL, pinned_at INTEGER NOT NULL, PRIMARY KEY (owner, space, item_id))")
                db.execute("INSERT INTO pin VALUES ('alice', 'alice', 'i1', 'a.pdf', '1-aa', 10, 5)")
            }
            override fun upgrade(db: SqlDb, oldVersion: Int, newVersion: Int) = Unit
        }
        // the helper opens lazily: a query makes it create the version 1 file
        val old = openAndroidSqlDb(RuntimeEnvironment.getApplication(), name, v1)
        assertEquals(1, old.query("SELECT count(*) AS n FROM pin") { it.long("n") }.single().toInt())
        old.close()
        val up = openAndroidSqlDb(RuntimeEnvironment.getApplication(), name, FilesSchema)
        try {
            assertEquals(1, SqlPinStore(up, "alice").all().size)
            val u = SqlUploadStore(up, "alice")
            u.save(UploadJob("j", "alice", UploadRequest("o", "a.txt", 1), "ref", 1)); assertEquals(1, u.load().size)
        } finally { up.close() }
    }

    @Test fun androidNormaliserMatchesTheServerRule() {
        assertTrue(FilesNames.collide("café.md", "café.md", AndroidNameNormalizer))
        assertTrue(!FilesNames.collide("Straße", "STRASSE", AndroidNameNormalizer))
    }

    @Test fun aFileBiggerThanTheCapIsKeptAndTheOthersGo() {
        val idx = LocalFileIndex(db, "alice", SqlPinStore(db, "alice"), capBytes = 250)
        idx.record(LocalFile("alice", "a", "1", "fa", 100, 1))
        val gone = idx.record(LocalFile("alice", "big", "1", "fbig", 700, 2))
        assertEquals(listOf("fa"), gone, "the new 700 > 250 stays, the older one goes")
        assertEquals("fbig", idx.find("alice", "big", "1", 3)?.file)
    }

    @Test fun aBigFileAloneIsNeverEvicted() {
        val idx = LocalFileIndex(db, "alice", SqlPinStore(db, "alice"), capBytes = 250)
        assertEquals(emptyList(), idx.record(LocalFile("alice", "big", "1", "fbig", 700, 1)))
        assertEquals("fbig", idx.find("alice", "big", "1", 2)?.file)
    }

    @Test fun aCopyInUseSurvivesAConcurrentRecord() {
        val pins = SqlPinStore(db, "alice")
        val open = LocalFile("alice", "open", "1", "fopen", 200, 1)
        LocalFileIndex(db, "alice", pins, capBytes = 1000).also { it.record(open); it.record(LocalFile("alice", "b", "1", "fb", 100, 2)) }
        val idx = LocalFileIndex(db, "alice", pins, capBytes = 250)
        val gone = idx.evict(protect = setOf(LocalFileIndex.key(open)))
        assertEquals(listOf("fb"), gone, "the oldest, in use, is skipped; the next one goes")
        assertEquals("fopen", idx.find("alice", "open", "1", 5)?.file)
    }

    @Test fun pinnedFilesAreTheCopiesOfPinnedItemsOnly() {
        val pins = SqlPinStore(db, "alice")
        val idx = LocalFileIndex(db, "alice", pins)
        idx.record(LocalFile("s", "i1", "1-a", "f1", 5, 1)); idx.record(LocalFile("s", "i2", "1-b", "f2", 5, 2))
        assertTrue(idx.pinnedFiles().isEmpty()); assertTrue(!idx.isPinned("s", "i1"))
        pins.put(Pin("s", "i1", "a.pdf", "1-a", 5, 3))
        assertTrue(idx.isPinned("s", "i1")); assertTrue(!idx.isPinned("s", "i2"))
        assertEquals(listOf("f1"), idx.pinnedFiles().map { it.file })
    }

    // ---- "keep opened files for": the time policy of LocalFileIndex

    private val day = LocalFileIndex.DAY_MS

    @Test fun aCopyUnusedForMoreThanTheChosenDaysIsRemovedAndANewerOneStays() {
        val idx = LocalFileIndex(db, "alice", SqlPinStore(db, "alice"))   // default: 7 days
        idx.record(LocalFile("alice", "old", "1", "fold", 10, 1_000))
        idx.record(LocalFile("alice", "new", "1", "fnew", 10, 1_000 + 5 * day))
        assertEquals(listOf("fold"), idx.sweep(1_000 + 8 * day))
        assertEquals("fnew", idx.find("alice", "new", "1", 1_000 + 8 * day)?.file)
        assertNull(idx.find("alice", "old", "1", 1_000 + 8 * day))
    }

    @Test fun openingACopyRenewsItsTime() {
        val idx = LocalFileIndex(db, "alice", SqlPinStore(db, "alice"))
        idx.record(LocalFile("alice", "a", "1", "fa", 10, 0))
        assertEquals("fa", idx.find("alice", "a", "1", 6 * day)?.file)      // opened on day 6
        assertTrue(idx.sweep(12 * day).isEmpty(), "6 days after the last use is inside the 7")
        assertEquals(listOf("fa"), idx.sweep(14 * day))
    }

    @Test fun aPinnedItemIsNeverRemovedByTimeOrQuota() {
        val pins = SqlPinStore(db, "alice")
        val idx = LocalFileIndex(db, "alice", pins, capBytes = 5)
        idx.keep.days = 1
        idx.record(LocalFile("alice", "p", "1", "fp", 100, 0))
        pins.put(Pin("alice", "p", "p.pdf", "1", 100, 0))
        idx.record(LocalFile("alice", "q", "1", "fq", 100, 0))
        assertEquals(listOf("fq"), idx.sweep(400 * day))
        assertEquals("fp", idx.find("alice", "p", "1", 400 * day)?.file)
    }

    @Test fun theQuotaStillAppliesAfterTheTimeIsChecked() {
        val idx = LocalFileIndex(db, "alice", SqlPinStore(db, "alice"), capBytes = 150)
        idx.record(LocalFile("alice", "a", "1", "fa", 100, 1))
        // record() already applies the quota; a lowered cap then needs the sweep
        val small = LocalFileIndex(db, "alice", SqlPinStore(db, "alice"), capBytes = 50)
        assertEquals(listOf("fa"), small.sweep(2))
    }

    @Test fun alwaysMeansOnlyTheQuota() {
        val idx = LocalFileIndex(db, "alice", SqlPinStore(db, "alice"))
        idx.keep.days = 0
        idx.record(LocalFile("alice", "a", "1", "fa", 10, 0))
        assertTrue(idx.sweep(1000 * day).isEmpty())
    }

    @Test fun aCopyAViewerHasOpenIsProtected() {
        val idx = LocalFileIndex(db, "alice", SqlPinStore(db, "alice"))
        val f = LocalFile("alice", "a", "1", "fa", 10, 0)
        idx.record(f)
        assertTrue(idx.sweep(30 * day, protect = setOf(LocalFileIndex.key(f))).isEmpty())
    }

    @Test fun theChoiceIsKeptPerProfileAndOnlyKnownValuesCount() {
        val a = KeepDays(db, "alice"); val b = KeepDays(db, "bob")
        assertEquals(7, a.days, "default: a week")
        a.days = 30; assertEquals(30, a.days); assertEquals(7, b.days)
        a.days = 0; assertEquals(0, a.days)
        db.execute("INSERT OR REPLACE INTO setting(owner, name, value) VALUES ('bob', 'keep_days', '999')")
        assertEquals(7, b.days, "a value that is not a choice reads as the default")
        assertFailsWith<IllegalArgumentException> { a.days = 5 }
        FilesOwnerData.wipe(db, "alice")
        assertEquals(7, KeepDays(db, "alice").days, "sign-out forgets the choice")
    }

    @Test fun aLaterFileDateKeepsACopyThatWasLastOpenedLongAgo() {
        val idx = LocalFileIndex(db, "alice", SqlPinStore(db, "alice"))
        idx.record(LocalFile("alice", "a", "1", "fa", 10, 0)); idx.record(LocalFile("alice", "b", "1", "fb", 10, 0))
        assertEquals(listOf("fb"), idx.sweep(30 * day, usedAt = { if (it.file == "fa") 29 * day else 0 }))
    }

    @Test fun anotherPersonNeverSeesTheCacheOfTheOneBeforeButARenewedTokenLosesNothing() {
        val pins = SqlPinStore(db, "mac")
        val cache = SqlFilesCache(db)
        cache.put("mac|native|folder|alice||", CachedEntry("[1]", 1))
        pins.put(Pin("alice", "i1", "a.pdf", "1-aa", 10, 5))
        LocalFileIndex(db, "mac", pins).record(LocalFile("alice", "i1", "1-aa", "f1", 10, 5))
        // first run of this code over an existing file: no person on record, only the cached answers go
        FilesAccountGuard.open(db, "mac", "t1")
        assertNull(cache.get("mac|native|folder|alice||"))
        assertNull(FilesAccountGuard.identify(db, "mac", "p1", "t1"))
        assertEquals(1, pins.all().size)
        // the same token again: nothing happens
        cache.put("mac|native|folder|alice||", CachedEntry("[1]", 1))
        FilesAccountGuard.open(db, "mac", "t1")
        assertEquals("[1]", cache.get("mac|native|folder|alice||")?.json)
        // a renewed token of the SAME person: the cached answers go at once (whose they are is not known yet), pins and copies stay
        FilesAccountGuard.open(db, "mac", "t2")
        assertNull(cache.get("mac|native|folder|alice||"))
        assertNull(FilesAccountGuard.identify(db, "mac", "p1", "t2"))
        assertEquals(1, pins.all().size); assertEquals("f1", LocalFileIndex(db, "mac", pins).find("alice", "i1", "1-aa", 9)?.file)
        // another person: everything of the owner goes, the files to delete are named
        FilesAccountGuard.open(db, "mac", "t3")
        val wiped = FilesAccountGuard.identify(db, "mac", "p2", "t3")
        assertEquals(listOf("f1"), wiped?.localCopies)
        assertTrue(pins.all().isEmpty())
        assertNull(FilesAccountGuard.identify(db, "mac", "p2", "t3"))
    }

    @Test fun aWipeNeverNamesTheFilesAnUploadWasPickedFrom() {
        val uploads = SqlUploadStore(db, "mac")
        uploads.save(UploadJob("j1", "mac", UploadRequest("0190c0de-0000-4000-8000-0000000000aa", "a.txt", 1), "/Users/alex/Documents/a.txt", 1))
        FilesAccountGuard.identify(db, "mac", "p1", "t1")
        val wiped = FilesAccountGuard.identify(db, "mac", "p2", "t2")
        // the queue row goes (it cannot run for the other person) and the source is LISTED for the host, which decides; the Mac deletes none
        assertEquals(listOf("/Users/alex/Documents/a.txt"), wiped?.uploadSources)
        assertTrue(uploads.load().isEmpty())
    }

    @Test fun theRuleForFilesOutsideTheIndex() {
        assertTrue(KeepExpiry.isExpired(0, 8 * day, 7, pinned = false))
        assertTrue(!KeepExpiry.isExpired(0, 8 * day, 7, pinned = true))
        assertTrue(!KeepExpiry.isExpired(0, 29 * day, 0, pinned = false), "always: a month for what the quota does not cover")
        assertTrue(KeepExpiry.isExpired(0, 31 * day, 0, pinned = false))
    }

    /** A version 2 file (before this setting) opens with the new table and keeps what it had. */
    @Test fun aVersion2DatabaseGainsTheSettingTable() {
        val name = "files-v2-${System.nanoTime()}.db"
        val v2 = object : io.github.enricof64.eri.store.DbSchema {
            override val version = 2
            override fun create(db: SqlDb) {
                db.execute("CREATE TABLE cache (key TEXT PRIMARY KEY NOT NULL, json TEXT NOT NULL, saved_at INTEGER NOT NULL)")
                db.execute("CREATE TABLE pin (owner TEXT NOT NULL, space TEXT NOT NULL, item_id TEXT NOT NULL, path TEXT NOT NULL, etag TEXT NOT NULL, size INTEGER NOT NULL, pinned_at INTEGER NOT NULL, PRIMARY KEY (owner, space, item_id))")
                db.execute("INSERT INTO pin VALUES ('alice', 'alice', 'i1', 'a.pdf', '1-aa', 10, 5)")
            }
            override fun upgrade(db: SqlDb, oldVersion: Int, newVersion: Int) = Unit
        }
        val old = openAndroidSqlDb(RuntimeEnvironment.getApplication(), name, v2)
        assertEquals(1, old.query("SELECT count(*) AS n FROM pin") { it.long("n") }.single().toInt())
        old.close()
        val up = openAndroidSqlDb(RuntimeEnvironment.getApplication(), name, FilesSchema)
        try {
            assertEquals(1, SqlPinStore(up, "alice").all().size)
            KeepDays(up, "alice").days = 1
            assertEquals(1, KeepDays(up, "alice").days)
        } finally { up.close() }
    }
}

/** The prefix scan the offline search reads the cached folders with. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [34])
class SqlFilesCacheScanTest {
    @Test fun scanMatchesAPrefixAndTreatsLikeCharactersLiterally() {
        val db = openAndroidSqlDb(RuntimeEnvironment.getApplication(), "files-scan-${System.nanoTime()}.db", FilesSchema)
        try {
            val c = SqlFilesCache(db)
            c.put("a_b|native|folder|s1", CachedEntry("1", 1)); c.put("axb|native|folder|s1", CachedEntry("2", 2))
            c.put("a%b|native|folder|s1", CachedEntry("3", 3)); c.put("a_b|native|spaces", CachedEntry("4", 4))
            assertEquals(listOf("a_b|native|folder|s1"), c.scan("a_b|native|folder|").map { it.first })
            assertEquals(listOf("a%b|native|folder|s1"), c.scan("a%b|").map { it.first })
            assertTrue(c.scan("zz|").isEmpty())
        } finally { db.close() }
    }
}
