// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.archive.app

import io.github.enricof64.eri.files.BrowseController
import io.github.enricof64.eri.files.Entry
import io.github.enricof64.eri.files.FakeBackend
import io.github.enricof64.eri.files.FileItem
import io.github.enricof64.eri.files.FilesError
import io.github.enricof64.eri.files.FilesLoad
import io.github.enricof64.eri.files.FilesRepository
import io.github.enricof64.eri.files.MemoryFilesCache
import io.github.enricof64.eri.files.MemoryPinStore
import io.github.enricof64.eri.files.Pin
import io.github.enricof64.eri.files.SearchReducer
import io.github.enricof64.eri.files.SearchState
import io.github.enricof64.eri.files.Space
import io.github.enricof64.eri.files.SpaceGroup
import kotlinx.coroutines.test.runTest
import java.io.ByteArrayOutputStream
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertIs
import kotlin.test.assertTrue

class ErifRulesTest {
    private fun item(id: String, name: String, dir: Boolean = false, size: Long = 1, mtime: Long = 0) =
        Entry(FileItem(id = id, name = name, isDir = dir, size = size, mtime = mtime), name)

    @Test fun foldersFirstNaturalNamesAndHiddenOff() {
        val all = listOf(item("1", "b10.txt"), item("2", "B2.txt"), item("3", "zeta", dir = true), item("4", ".secret"), item("5", "alpha", dir = true))
        assertEquals(listOf("alpha", "zeta", "B2.txt", "b10.txt"), ErifRules.arrange(all, SortBy.NAME, false).map { it.item.name })
        assertEquals(5, ErifRules.arrange(all, SortBy.NAME, true).size)
    }

    @Test fun byDateIsNewestFirst() {
        val all = listOf(item("1", "old", mtime = 1), item("2", "new", mtime = 9), item("3", "dir", dir = true))
        assertEquals(listOf("dir", "new", "old"), ErifRules.arrange(all, SortBy.DATE, true).map { it.item.name })
    }

    @Test fun twoFilesWithTheSameNameStayTwoRows() {
        val all = listOf(item("1", "a.txt"), item("2", "a.txt"))
        assertEquals(2, ErifRules.arrange(all, SortBy.NAME, true).size)
    }

    @Test fun spacesAreGroupedAndFolderOnlyOnesLeftOut() {
        val spaces = listOf(
            Space(name = "personal-nova", kind = "personal", scope = "nova", root = "r1"),
            Space(name = "family", kind = "family", scope = "family", root = "r2"),
            Space(name = "projects", kind = "projects", scope = "nova", root = "r3"),
            Space(name = "luna-docs", kind = "personal", scope = "luna", root = null, sharedRoots = listOf("x")),
        )
        val groups = ErifRules.groupsInOrder(ErifRules.spaceRows(spaces))
        assertEquals(listOf(SpaceGroup.MINE, SpaceGroup.FAMILY, SpaceGroup.PROJECTS), groups.map { it.first })
        assertEquals(listOf("Nova"), groups[0].second.map { it.title })
        assertEquals(listOf("Projects"), groups[2].second.map { it.title })
    }

    @Test fun problemsAreFewKinds() {
        assertEquals(ErifRules.Problem.SIGN_IN, ErifRules.problem(FilesError.Unauthorized()))
        assertEquals(ErifRules.Problem.DENIED, ErifRules.problem(FilesError.Forbidden()))
        assertEquals(ErifRules.Problem.NOT_FOUND, ErifRules.problem(FilesError.NotFound()))
        assertEquals(ErifRules.Problem.NO_CONNECTION, ErifRules.problem(FilesError.Unreachable()))
        assertEquals(ErifRules.Problem.NO_CONNECTION, ErifRules.problem(FilesError.Timeout()))
        assertEquals(ErifRules.Problem.BUSY, ErifRules.problem(FilesError.Server(503)))
        assertEquals(ErifRules.Problem.TOO_LARGE, ErifRules.problem(FilesError.TooLarge()))
        assertEquals(ErifRules.Problem.OTHER, ErifRules.problem(FilesError.Decode("x")))
    }

    @Test fun ageUsesTheCoarsestUnit() {
        assertEquals(ErifRules.AgeUnit.MINUTES to 1, ErifRules.age(5_000))
        assertEquals(ErifRules.AgeUnit.MINUTES to 59, ErifRules.age(59 * 60_000L))
        assertEquals(ErifRules.AgeUnit.HOURS to 3, ErifRules.age(3 * 3_600_000L + 5))
        assertEquals(ErifRules.AgeUnit.DAYS to 2, ErifRules.age(49 * 3_600_000L))
    }

    @Test fun cacheNameKeepsSameNamedFilesApart() {
        val a = ErifRules.cacheName(FileItem(id = "id-1", name = "../x/a b.txt"))
        val b = ErifRules.cacheName(FileItem(id = "id-2", name = "../x/a b.txt"))
        assertTrue('/' !in a && a != b)
    }

    // ---- with the fake Files client (invented data) ----

    private fun repo(b: FakeBackend, now: () -> Long = { 1_000 }) = FilesRepository(b, "nova", MemoryFilesCache(), now = now)

    @Test fun browsingAFolderThroughTheSharedController() = runTest {
        val b = FakeBackend()
        val pins = MemoryPinStore()
        val c = BrowseController(repo(b), pins) { 1_000 }
        val space = (repo(b).spaces() as FilesLoad.Ready).data.first { it.name == "alice" }
        c.openSpace(space)
        assertTrue(ErifRules.arrange(c.state.value.entries, SortBy.NAME, false).first().item.isDir)
        c.open(c.state.value.entries.first { it.item.name == "Notes" })
        assertEquals(listOf("alice", "Notes"), c.state.value.crumbs.map { it.title })
        assertEquals(setOf("shopping.md", "Café menu.txt"), c.state.value.entries.map { it.item.name }.toSet())
        // a file kept on the phone shows as kept
        val file = c.state.value.entries.first { it.item.name == "shopping.md" }
        pins.put(Pin("alice", file.item.id, file.path, file.item.etag, file.item.size, 1))
        c.refresh()
        assertEquals(setOf(file.item.id), c.state.value.pinned)
    }

    @Test fun offlineServesTheLastSavedListWithItsAge() = runTest {
        val b = FakeBackend()
        var clock = 1_000L
        val r = repo(b) { clock }
        val c = BrowseController(r, MemoryPinStore()) { clock }
        val space = (r.spaces() as FilesLoad.Ready).data.first { it.name == "alice" }
        c.openSpace(space)
        clock += 3 * 3_600_000L
        b.failures.addLast(FilesError.Unreachable("down"))
        c.refresh()
        val off = c.state.value.offline
        assertEquals(ErifRules.AgeUnit.HOURS to 3, ErifRules.age(off!!.ageMs))
        assertTrue(c.state.value.entries.isNotEmpty())
    }

    @Test fun aSignInProblemIsShownNotHiddenByOldData() = runTest {
        val b = FakeBackend()
        val r = repo(b)
        val c = BrowseController(r, MemoryPinStore()) { 1_000 }
        val space = (r.spaces() as FilesLoad.Ready).data.first { it.name == "alice" }
        c.openSpace(space)
        b.failures.addLast(FilesError.Forbidden("no"))
        c.refresh()
        assertEquals(ErifRules.Problem.DENIED, ErifRules.problem(c.state.value.error!!))
        assertTrue(c.state.value.entries.isEmpty())
    }

    @Test fun searchByNameFindsFilesAndFallsBackToThePhone() = runTest {
        val b = FakeBackend()
        val r = repo(b)
        val live = r.search("shopping")
        val s = SearchReducer.reduce("shopping", emptyList(), live, 0)
        assertIs<SearchState.Results>(s)
        assertEquals("shopping.md", s.items.single().item.name)
        assertIs<SearchState.Empty>(SearchReducer.reduce("zzz", emptyList(), r.search("zzz"), 0))
    }

    @Test fun downloadReportsProgressAndWritesEveryByte() = runTest {
        val b = FakeBackend()
        val r = repo(b)
        val space = (r.spaces() as FilesLoad.Ready).data.first { it.name == "alice" }
        val c = BrowseController(r, MemoryPinStore()) { 1 }
        c.openSpace(space)
        c.open(c.state.value.entries.first { it.item.name == "Notes" })
        val f = c.state.value.entries.first { it.item.name == "shopping.md" }.item
        val out = ByteArrayOutputStream()
        val seen = ArrayList<Float>()
        ErifRules.download(b, "alice", f, out) { seen += it }
        assertEquals("# Shopping\n- bread\n", out.toString("UTF-8"))
        assertEquals(0f, seen.first())
        assertEquals(1f, seen.last())
        assertTrue(seen.zipWithNext().all { (x, y) -> y >= x })
    }

    @Test fun aFileThatEndsEarlyIsAnErrorNotAShortCopy() = runTest {
        val b = FakeBackend()
        val r = repo(b)
        val space = (r.spaces() as FilesLoad.Ready).data.first { it.name == "alice" }
        val c = BrowseController(r, MemoryPinStore()) { 1 }
        c.openSpace(space)
        c.open(c.state.value.entries.first { it.item.name == "Notes" })
        val f = c.state.value.entries.first { it.item.name == "shopping.md" }.item
        assertFailsWith<FilesError.SizeMismatch> { ErifRules.download(b, "alice", f.copy(size = f.size + 50), ByteArrayOutputStream()) {} }
    }

    @Test fun aFailureWhileDownloadingIsAFilesError() = runTest {
        val b = FakeBackend()
        b.failures.addLast(FilesError.Unreachable("down"))
        val f = FileItem(id = "x", name = "a.txt", size = 10)
        val e = assertFailsWith<FilesError> { ErifRules.download(b, "alice", f, ByteArrayOutputStream()) {} }
        assertEquals(ErifRules.Problem.NO_CONNECTION, ErifRules.problem(e))
    }
}
