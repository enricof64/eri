// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertIs
import kotlin.test.assertNull
import kotlin.test.assertTrue

class RepositoryAndFakeTest {
    private var now = 1_800_000_000_000L
    private val fake = FakeBackend()
    private val cache = MemoryFilesCache()
    private fun repo(owner: String = "alice", backend: FilesBackend = fake) = FilesRepository(backend, owner, cache, now = { now })
    private val op = "0190c0de-0000-4000-8000-0000000000"

    // ---- repository ----
    @Test fun browsingCarriesThePathDown() = runTest {
        val r = repo()
        val root = assertIs<FilesLoad.Ready<Folder>>(r.folder("alice", null, "")).data
        assertEquals(listOf("Notes", "Taxes"), root.entries.map { it.item.name })
        val taxes = root.entries.first { it.item.name == "Taxes" }
        val sub = assertIs<FilesLoad.Ready<Folder>>(r.folder("alice", taxes.item.id, taxes.path)).data
        assertEquals("Taxes/2026", sub.entries.single().path)
    }

    @Test fun unreachableServesTheCacheWithItsAge() = runTest {
        val r = repo(); r.spaces()
        now += 3 * 24 * 3_600_000L
        fake.failures.add(FilesError.Unreachable())
        val l = assertIs<FilesLoad.Ready<List<Space>>>(r.spaces())
        assertEquals(3, l.data.size); assertEquals(3 * 24 * 3_600_000L, l.offline?.ageMs)
    }

    @Test fun offlineWithNothingCachedIsAFailure() = runTest {
        fake.failures.add(FilesError.Timeout())
        assertIs<FilesError.Timeout>(assertIs<FilesLoad.Failed>(repo().spaces()).error)
    }

    @Test fun signInProblemsAreNeverMaskedByOldData() = runTest {
        val r = repo(); r.spaces()
        fake.failures.add(FilesError.Unauthorized()); fake.failures.add(FilesError.Unauthorized()) // still refused after the silent retry
        assertIs<FilesError.Unauthorized>(assertIs<FilesLoad.Failed>(r.spaces()).error)
    }

    @Test fun aSingle401IsRetriedOnceSilently() = runTest {
        val r = repo()
        fake.failures.add(FilesError.Unauthorized())
        val l = assertIs<FilesLoad.Ready<List<Space>>>(r.spaces())
        assertEquals(3, l.data.size); assertNull(l.offline)
        assertEquals(2, fake.callLog.count { it == "spaces" }, "one failed call, one retry")
    }

    @Test fun aSingle401ByTheFolderReadIsRetriedToo() = runTest {
        val r = repo()
        fake.failures.add(FilesError.Unauthorized())
        assertIs<FilesLoad.Ready<Folder>>(r.folder("alice", null, ""))
    }

    @Test fun networkAndServerErrorsAreNotSignInErrorsAndAreNotRetried() = runTest {
        for (e in listOf(FilesError.Unreachable(), FilesError.Timeout(), FilesError.Server(502), FilesError.Busy())) {
            val r = FilesRepository(fake, "o-" + e.code, MemoryFilesCache(), now = { now })
            fake.callLog.clear()
            fake.failures.add(e)
            val f = assertIs<FilesLoad.Failed>(r.spaces()).error
            assertTrue(f !is FilesError.Unauthorized && f !is FilesError.Forbidden, e.code)
            assertEquals(1, fake.callLog.count { it == "spaces" }, e.code)
            assertTrue(f.i18nKey != "error.files.unauthorized")
        }
    }

    @Test fun aRealForbiddenIsNotRetried() = runTest {
        val r = repo(); fake.callLog.clear()
        fake.failures.add(FilesError.Forbidden())
        assertIs<FilesError.Forbidden>(assertIs<FilesLoad.Failed>(r.spaces()).error)
        assertEquals(1, fake.callLog.count { it == "spaces" })
    }

    @Test fun cachedSpacesAreAvailableAtOnceWithoutTheNetwork() = runTest {
        val r = repo()
        assertNull(r.cachedSpaces())
        r.spaces()
        fake.callLog.clear()
        assertEquals(3, r.cachedSpaces()?.size)
        assertTrue(fake.callLog.isEmpty())
        r.forget(); assertNull(r.cachedSpaces())
        assertNull(repo("bob").cachedSpaces())
    }

    @Test fun httpStatusMappingKeepsSignInForTheRealCodesOnly() {
        assertIs<FilesError.Unauthorized>(FilesError.fromHttp(401, null))
        assertIs<FilesError.Forbidden>(FilesError.fromHttp(403, null))
        assertIs<FilesError.Busy>(FilesError.fromHttp(503, null))
        assertIs<FilesError.Server>(FilesError.fromHttp(502, null))
        assertIs<FilesError.Timeout>(FilesError.fromHttp(504, null))
    }

    @Test fun oneProfilesCacheIsNotReadForAnother() = runTest {
        repo("alice").spaces()
        fake.failures.add(FilesError.Unreachable())
        assertIs<FilesLoad.Failed>(repo("bob").spaces())
    }

    @Test fun searchIsEmptyForABlankQueryAndCarriesPaths() = runTest {
        val r = repo()
        assertTrue(assertIs<FilesLoad.Ready<List<Entry>>>(r.search("  ")).data.isEmpty())
        val hit = assertIs<FilesLoad.Ready<List<Entry>>>(r.search("declaration")).data.single()
        assertEquals("Taxes/2026/declaration.pdf", hit.path)
    }

    @Test fun pinStatus() {
        val e = Entry(FileItem("i", "a.txt", etag = "2-b"), "Notes/a.txt")
        val pin = Pin("alice", "i", "Notes/a.txt", "2-b", 1, 0)
        assertEquals(PinStatus.UP_TO_DATE, Pins.status(pin, e))
        assertEquals(PinStatus.STALE, Pins.status(pin.copy(etag = "1-a"), e))
        assertEquals(PinStatus.MOVED, Pins.status(pin.copy(path = "old/a.txt"), e))
        assertEquals(PinStatus.GONE, Pins.status(pin, null))
        val s = MemoryPinStore(); s.put(pin); assertEquals(1, s.all().size); s.remove("alice", "i"); assertTrue(s.all().isEmpty())
    }

    // ---- the fake follows the server's rules ----
    @Test fun nameKeysAreUniquePerFolder() = runTest {
        val r = fake.apply("alice", listOf(FileOp.Mkdir("${op}01", "Notes/NOTES2"), FileOp.Mkdir("${op}02", "Notes/notes2")))
        assertIs<OpOutcome.Done>(r[0]); assertIs<FilesError.NameExists>(assertIs<OpOutcome.Failed>(r[1]).error)
    }

    @Test fun moveRenameAndTheStaleBase() = runTest {
        val a = fake.searchNames("shopping.md").single()
        val ok = fake.apply("alice", listOf(FileOp.Move("${op}03", "Notes/shopping.md", "Notes/groceries.md", basePlaceRev = a.placeRev)))
        assertEquals(a.id, assertIs<OpOutcome.Done>(ok[0]).item.id, "a rename keeps the item identity")
        val stale = fake.apply("alice", listOf(FileOp.Move("${op}04", "Notes/groceries.md", "Notes/x.md", basePlaceRev = a.placeRev)))
        assertIs<FilesError.Stale>(assertIs<OpOutcome.Failed>(stale[0]).error)
    }

    @Test fun expectedItemGuardsARecreatedName() = runTest {
        val r = fake.apply("alice", listOf(FileOp.Delete("${op}05", "Notes/shopping.md", expectedItem = "0190c0de-0000-7000-8000-999999999999")))
        assertIs<FilesError.ItemMismatch>(assertIs<OpOutcome.Failed>(r[0]).error)
    }

    @Test fun deletingAFolderNeedsItsRevisionThenGoesToTrashAndRestores() = runTest {
        val r1 = fake.apply("alice", listOf(FileOp.Delete("${op}06", "Taxes")))
        assertIs<FilesError.DirRevRequired>(assertIs<OpOutcome.Failed>(r1[0]).error)
        val folder = fake.listFolder("alice").items.first { it.name == "Taxes" }
        val r2 = fake.apply("alice", listOf(FileOp.Delete("${op}07", "Taxes", baseDirRev = folder.dirRev)))
        assertIs<OpOutcome.Done>(r2[0])
        assertTrue(fake.searchNames("declaration").isEmpty())
        val t = fake.trash("alice").single()
        assertIs<OpOutcome.Done>(fake.apply("alice", listOf(FileOp.RestoreTrash("${op}08", t.id)))[0])
        assertEquals(1, fake.searchNames("declaration").size)
    }

    @Test fun aRetriedOperationIdReturnsTheStoredResult() = runTest {
        val a = fake.apply("alice", listOf(FileOp.Mkdir("${op}09", "Once")))
        val b = fake.apply("alice", listOf(FileOp.Mkdir("${op}09", "Once")))
        assertEquals(assertIs<OpOutcome.Done>(a[0]).item.id, assertIs<OpOutcome.Done>(b[0]).item.id)
    }

    @Test fun theSameOperationIdWithAnotherRequestIsRefused() = runTest {
        fake.apply("alice", listOf(FileOp.Mkdir("${op}20", "One")))
        assertIs<FilesError.OpIdReused>(assertIs<OpOutcome.Failed>(fake.apply("alice", listOf(FileOp.Mkdir("${op}20", "Two")))[0]).error)
        val h = fake.openUpload("alice", UploadRequest("${op}21", "a.txt", 1))
        fake.appendUpload("alice", h.id, 0, byteArrayOf(1)); fake.commitUpload("alice", h.id)
        assertFailsWith<FilesError.OpIdReused> { fake.openUpload("alice", UploadRequest("${op}21", "b.txt", 1)) }
    }

    @Test fun cycleAndInvalidNames() = runTest {
        assertIs<FilesError.Cycle>(assertIs<OpOutcome.Failed>(fake.apply("alice", listOf(FileOp.Move("${op}10", "Taxes", "Taxes/2026/Taxes")))[0]).error)
        assertIs<FilesError.InvalidName>(assertIs<OpOutcome.Failed>(fake.apply("alice", listOf(FileOp.Mkdir("${op}11", "a/../b")))[0]).error)
    }

    @Test fun readersCannotWriteAndOnlyTheOwnerSeesMembers() = runTest {
        assertFailsWith<FilesError.Forbidden> { fake.apply("bob-shared", listOf(FileOp.Mkdir("${op}12", "x"))) }
        assertFailsWith<FilesError.Forbidden> { fake.members("family") }
        assertEquals(listOf("bob", "carla"), fake.members("alice").members.map { it.member })
        fake.setMember("alice", "carla", SpaceRole.READ)
        assertEquals("read", fake.members("alice").members.first { it.member == "carla" }.role)
    }

    @Test fun readingPreviewsAndPdfIsClientRender() = runTest {
        val md = fake.searchNames("shopping").single()
        assertEquals("text", fake.preview("alice", md.id).kind)
        val pdf = fake.searchNames("declaration").single()
        assertFailsWith<FilesError.ClientRender> { fake.preview("alice", pdf.id) }
        assertEquals("# Sh", fake.readContent("alice", md.id, 0, 4).decodeToString())
    }

    @Test fun changesFeedAndResync() = runTest {
        val p = fake.changes("alice")
        assertTrue(p.changes.isNotEmpty())
        fake.apply("alice", listOf(FileOp.Mkdir("${op}13", "New")))
        assertEquals("New", fake.changes("alice", p.cursor).changes.single().name)
        assertFailsWith<FilesError.Resync> { fake.changes("alice", "99.1") }
    }

    @Test fun inventedDataOnly() = runTest {
        val names = fake.spaces().map { it.name }
        assertEquals(listOf("alice", "family", "bob-shared"), names)
        assertNull(fake.spaces().first().kind.takeIf { it.isEmpty() })
    }
}
