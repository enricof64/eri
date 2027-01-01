// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertIs
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** The trash screen's logic and the folder picker, over the [FakeBackend] (invented data: Alice's space). */
class TrashAndPickerTest {
    private val caps = Capabilities(Capabilities.NATIVE.supported + Capability.TRASH_PURGE)
    private val fake = FakeBackend(capabilities = caps)
    private val gated = GatedBackend(fake)
    private var n = 0
    private fun writer() = WriteController(gated, "alice", { "0190c0de-0000-4000-8000-" + (++n).toString().padStart(12, '0') }, { 1_800_000_000L })
    private fun repo() = FilesRepository(gated, "owner", MemoryFilesCache(), now = { 1L })

    private suspend fun trashed(path: String) {
        var parent: String? = null
        val parts = FilePath.split(path)
        for (p in parts.dropLast(1)) parent = fake.listFolder("alice", parent).items.first { it.name == p }.id
        val item = fake.listFolder("alice", parent).items.first { it.name == parts.last() }
        assertIs<WriteResult.Done>(writer().delete(item, path))
    }

    @Test fun theTrashListsNewestFirstAndRestoreBringsTheFileBack() = runTest {
        trashed("Notes/shopping.md"); trashed("Taxes/2026/receipt-garage.png")
        val c = TrashController(gated, "alice", writer())
        val l = assertIs<TrashController.Listing.Ready>(c.list()).entries
        assertEquals(2, l.size)
        assertTrue(l[0].id > l[1].id || l[0].ts >= l[1].ts)
        val shop = l.first { TrashController.title(it) == "shopping.md" }
        assertEquals("Notes", TrashController.place(shop))
        assertIs<WriteResult.Done>(c.restore(shop))
        assertEquals(1, assertIs<TrashController.Listing.Ready>(c.list()).entries.size)
    }

    @Test fun undoPutsTheJustTrashedFileBackAndOnlyThatOne() = runTest {
        trashed("Notes/shopping.md"); trashed("Notes/Café menu.txt")
        val c = TrashController(gated, "alice", writer())
        assertIs<WriteResult.Done>(c.undoDelete("Notes/shopping.md"))
        val left = assertIs<TrashController.Listing.Ready>(c.list()).entries
        assertEquals(listOf("Café menu.txt"), left.map { TrashController.title(it) })
        assertTrue(fake.listFolder("alice", fake.listFolder("alice", null).items.first { it.name == "Notes" }.id).items.any { it.name == "shopping.md" })
    }

    @Test fun undoOfSomethingNotInTheTrashIsANotFoundNotAGuess() = runTest {
        val r = TrashController(gated, "alice", writer()).undoDelete("Notes/never-deleted.md")
        assertIs<FilesError.NotFound>(assertIs<WriteResult.Failed>(r).error)
    }

    @Test fun purgeAndEmptyDeleteForGoodOnlyWhereTheBackendCan() = runTest {
        trashed("Notes/shopping.md"); trashed("Notes/Café menu.txt")
        val c = TrashController(gated, "alice", writer())
        val l = assertIs<TrashController.Listing.Ready>(c.list()).entries
        assertIs<WriteResult.Done>(c.purge(l[0]))
        assertEquals(1, assertIs<TrashController.Listing.Ready>(c.list()).entries.size)
        assertIs<WriteResult.Done>(c.empty())
        assertTrue(assertIs<TrashController.Listing.Ready>(c.list()).entries.isEmpty())
    }

    @Test fun withoutTheCapabilityNothingReachesTheBackend() = runTest {
        val plain = GatedBackend(FakeBackend())   // NATIVE: no TRASH_PURGE
        val r = TrashController(plain, "alice", writer()).empty()
        assertIs<FilesError.CapabilityMissing>(assertIs<WriteResult.Failed>(r).error)
        assertFalse(FilesGate.allowed(FilesAction.EMPTY_TRASH, Capabilities.NATIVE, SpaceRole.OWNER))
        assertFalse(FilesGate.allowed(FilesAction.PURGE_TRASH_ITEM, Capabilities.NATIVE, SpaceRole.OWNER))
    }

    @Test fun purgeAndEmptyAreRoleGated() {
        assertTrue(FilesGate.allowed(FilesAction.PURGE_TRASH_ITEM, caps, SpaceRole.WRITE))
        assertFalse(FilesGate.allowed(FilesAction.PURGE_TRASH_ITEM, caps, SpaceRole.READ))
        assertFalse(FilesGate.allowed(FilesAction.EMPTY_TRASH, caps, SpaceRole.WRITE))
        assertTrue(FilesGate.allowed(FilesAction.EMPTY_TRASH, caps, SpaceRole.OWNER))
        // a reader may look and a writer may restore
        assertTrue(FilesGate.allowed(FilesAction.VIEW_TRASH, Capabilities.NATIVE, SpaceRole.READ))
        assertFalse(FilesGate.allowed(FilesAction.RESTORE_TRASH, Capabilities.NATIVE, SpaceRole.READ))
        assertTrue(FilesGate.allowed(FilesAction.RESTORE_TRASH, Capabilities.NATIVE, SpaceRole.WRITE))
    }

    @Test fun aListFailureIsShownNotThrown() = runTest {
        fake.failures.addLast(FilesError.Unreachable("down"))
        assertIs<TrashController.Listing.Failed>(TrashController(gated, "alice", writer()).list())
    }

    // ---- the picker ----
    @Test fun theMovePickerStaysInTheSpaceListsOnlyFoldersAndRefusesTheFolderItself() = runTest {
        val spaces = fake.spaces()
        val p = FolderPicker(repo(), spaces, lockedSpace = "alice", disabled = { _, path -> FilePath.isInside(path, "Taxes") })
        p.start()
        assertEquals("alice", p.destination!!.space)
        assertEquals(listOf("Notes", "Taxes"), p.folders.map { it.item.name })
        assertTrue(p.names.containsAll(listOf("Notes", "Taxes")))
        val taxes = p.folders.first { it.item.name == "Taxes" }
        assertTrue(p.isDisabled(taxes))
        p.open(taxes)                                  // refused: still at the root
        assertEquals("", p.destination!!.path)
        p.open(p.folders.first { it.item.name == "Notes" })
        assertEquals("Notes", p.destination!!.path)
        assertTrue(p.canChooseHere)
        assertTrue("shopping.md" in p.names)           // the move checks the name against ALL entries, files too
        assertTrue(p.up()); assertEquals("", p.destination!!.path)
        assertFalse(p.up())                            // locked to one space: the top closes the picker
    }

    @Test fun theDestinationPickerOffersOnlySpacesWhereThePersonCanWrite() = runTest {
        val p = FolderPicker(repo(), fake.spaces())
        assertEquals(listOf("alice", "family"), p.writable.map { it.name })   // bob-shared is read only
        p.start()
        assertNull(p.destination)                       // two spaces: the screen shows them first
        p.openSpace(p.writable.first { it.name == "family" })
        assertEquals("family", p.destination!!.space)
        assertTrue(p.up()); assertNull(p.destination)
    }

    @Test fun aMoveGoesThroughThePickedDestinationAndRefusesATakenName() = runTest {
        val w = writer()
        val p = FolderPicker(repo(), fake.spaces(), lockedSpace = "alice")
        p.start(); p.open(p.folders.first { it.item.name == "Taxes" })
        val shopping = fake.listFolder("alice", fake.listFolder("alice").items.first { it.name == "Notes" }.id).items.first { it.name == "shopping.md" }
        val d = p.destination!!
        val r = w.move(shopping, "Notes/shopping.md", d.path, p.names)
        assertEquals("shopping.md", assertIs<WriteResult.Done>(r).item!!.name)
        // moving it again into a place that now has the name is refused before the request
        val again = w.move(shopping.copy(), "Notes/shopping.md", d.path, p.names + "shopping.md")
        assertIs<FilesError.NameExists>(assertIs<WriteResult.Failed>(again).error)
    }
}
