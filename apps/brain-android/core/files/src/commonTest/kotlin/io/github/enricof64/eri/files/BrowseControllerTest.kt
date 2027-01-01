// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertIs
import kotlin.test.assertNotNull
import kotlin.test.assertTrue

class BrowseControllerTest {
    private val fake = FakeBackend()
    private val pins = MemoryPinStore()
    private var now = 1_800_000_000_000L
    private val repo = FilesRepository(fake, "alice", MemoryFilesCache(), now = { now })
    private val ctl = BrowseController(repo, pins) { now }

    @Test fun opensASpaceThenAFolderAndBack() = runTest {
        val space = fake.spaces().first { it.name == "alice" }
        ctl.openSpace(space)
        val root = ctl.state.value
        assertEquals(1, root.crumbs.size); assertTrue(root.entries.first().item.isDir, "folders first")
        val taxes = root.entries.first { it.item.name == "Taxes" }
        ctl.open(taxes)
        assertEquals("Taxes", ctl.current?.title); assertEquals(listOf("Taxes/2026"), ctl.state.value.entries.map { it.path })
        assertTrue(ctl.back()); assertEquals(1, ctl.state.value.crumbs.size)
        assertFalse(ctl.back(), "at the top there is nowhere to go back to")
    }

    @Test fun openFolderShowsAFoundFolderAsAPlaceOfItsOwn() = runTest {
        ctl.openSpace(fake.spaces().first { it.name == "alice" })
        val taxes = ctl.state.value.entries.first { it.item.name == "Taxes" }
        val other = BrowseController(repo, MemoryPinStore()) { now }
        other.openFolder(Crumb("alice", taxes.item.id, taxes.path, taxes.item.name))
        assertEquals("Taxes", other.current?.title)
        ctl.open(taxes)
        assertEquals(ctl.state.value.entries.map { it.path }, other.state.value.entries.map { it.path })
        assertFalse(other.back(), "a found folder is the top: back leaves the browser")
    }

    @Test fun offlineShowsTheCacheWithItsAge() = runTest {
        val space = fake.spaces().first { it.name == "alice" }
        ctl.openSpace(space)
        now += 3_600_000
        fake.failures.add(FilesError.Unreachable())
        ctl.refresh()
        assertNotNull(ctl.state.value.offline); assertEquals(3_600_000L, ctl.state.value.offline?.ageMs)
        assertTrue(ctl.state.value.entries.isNotEmpty())
    }

    @Test fun aSignInFailureIsNotMaskedByOldData() = runTest {
        val space = fake.spaces().first { it.name == "alice" }
        ctl.openSpace(space)
        fake.failures.add(FilesError.Unauthorized()); fake.failures.add(FilesError.Unauthorized()) // refused twice: the retry does not help
        ctl.refresh()
        assertIs<FilesError.Unauthorized>(ctl.state.value.error)
        assertTrue(ctl.state.value.entries.isEmpty())
    }

    @Test fun pinToggleIsBookkeepingForFilesOnly() = runTest {
        val space = fake.spaces().first { it.name == "alice" }
        ctl.openSpace(space)
        val taxes = ctl.state.value.entries.first { it.item.name == "Taxes" }
        ctl.togglePin(taxes, "alice"); assertTrue(pins.all().isEmpty(), "a folder is not pinned")
        ctl.open(taxes); ctl.open(ctl.state.value.entries.first())
        val file = ctl.state.value.entries.firstOrNull { !it.item.isDir } ?: return@runTest
        ctl.togglePin(file, "alice"); assertEquals(1, pins.all().size); assertTrue(file.item.id in ctl.state.value.pinned)
        ctl.togglePin(file, "alice"); assertTrue(pins.all().isEmpty())
    }

    @Test fun sweepFindsWhatChanged() {
        val p = Pin("alice", "i1", "a.pdf", "1-aa", 10, 0)
        val same = Entry(FileItem(id = "i1", name = "a.pdf", etag = "1-aa"), "a.pdf")
        val newer = Entry(FileItem(id = "i1", name = "a.pdf", etag = "2-bb"), "a.pdf")
        assertTrue(PinSweep.stale(listOf(p), mapOf("alice/i1" to same)).isEmpty())
        assertEquals(listOf(p), PinSweep.stale(listOf(p), mapOf("alice/i1" to newer)))
        assertEquals(listOf(p), PinSweep.stale(listOf(p), mapOf("alice/i1" to null)))
    }
}

class BrowseNavTest {
    private val taxes = Crumb("alice", "f1", "Taxes", "Taxes")
    private val stack = listOf(Crumb("alice", null, "", "alice"), taxes, Crumb("alice", "f2", "Taxes/2026", "2026", SharedFolder("alice", "f1", "Taxes", "write", "me")))

    @Test fun aStackSurvivesTheRoundTrip() = assertEquals(stack, BrowseNav.decode("p1", BrowseNav.encode("p1", stack)))
    @Test fun anotherProfileDoesNotGetTheStack() = assertTrue(BrowseNav.decode("p2", BrowseNav.encode("p1", stack)).isEmpty())
    @Test fun emptyOrDamagedTextIsNoStack() {
        assertTrue(BrowseNav.decode("p1", "").isEmpty())
        assertTrue(BrowseNav.decode("p1", "{not json").isEmpty())
        assertEquals("", BrowseNav.encode("p1", emptyList()))
    }

    @Test fun restoreReopensTheFolderAfterTheScreenWasRecreated() = runTest {
        val fake = FakeBackend()
        val repo = FilesRepository(fake, "alice", MemoryFilesCache(), now = { 1_800_000_000_000L })
        val first = BrowseController(repo, MemoryPinStore()) { 1L }
        first.openSpace(fake.spaces().first { it.name == "alice" })
        first.open(first.state.value.entries.first { it.item.name == "Taxes" })
        val saved = BrowseNav.encode("p1", first.state.value.crumbs)
        // a new controller, as after a rotation
        val second = BrowseController(repo, MemoryPinStore()) { 1L }
        second.restore(BrowseNav.decode("p1", saved))
        assertEquals("Taxes", second.current?.title)
        assertEquals(first.state.value.entries.map { it.path }, second.state.value.entries.map { it.path })
        assertTrue(second.back(), "the stack is whole: back goes to the space")
    }

    @Test fun dueAreTheListedPinnedFilesOfThatSpaceOnly() {
        val pinned = Pin("alice", "i1", "a.pdf", "1-aa", 10, 0)
        val other = Pin("bob", "i2", "b.pdf", "1-bb", 10, 0)
        val a = Entry(FileItem(id = "i1", name = "a.pdf", etag = "2-cc"), "a.pdf")
        val folder = Entry(FileItem(id = "i1", name = "d", isDir = true), "d")
        val loose = Entry(FileItem(id = "i3", name = "c.pdf", etag = "1-dd"), "c.pdf")
        assertEquals(listOf(pinned to a), PinSweep.due(listOf(pinned, other), "alice", listOf(a, loose)))
        assertTrue(PinSweep.due(listOf(pinned), "alice", listOf(folder)).isEmpty(), "a folder is never fetched")
        assertTrue(PinSweep.due(listOf(other), "alice", listOf(a)).isEmpty(), "a pin of another space is not this listing's")
    }
}
