// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertIs
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** SPEC 1011 on the app side: links above the files, opening the real target, an unavailable link, favourites. Invented data only. */
class FolderLinksTest {
    private val fake = FakeBackend().also { it.addProjectsSpace("projects-alice") }
    private val repo = FilesRepository(fake, "alice", MemoryFilesCache(), now = { 1_800_000_000_000L })
    private val ctl = BrowseController(repo, MemoryPinStore()) { 1_800_000_000_000L }.also { it.linkSpaces = setOf("projects-alice") }

    private suspend fun projectFolder(): String {
        fake.apply("projects-alice", listOf(FileOp.Mkdir("op-1", "Acme")))
        return fake.listFolder("projects-alice").items.first { it.name == "Acme" }.id
    }

    private suspend fun openProject(): String {
        val id = projectFolder()
        ctl.openSpace(fake.spaces().first { it.name == "projects-alice" })
        ctl.open(ctl.state.value.entries.first { it.item.name == "Acme" })
        return id
    }

    @Test fun aLinkShowsAboveTheFilesAndOpensTheRealFolder() = runTest {
        val proj = openProject()
        val taxes = fake.idOf("alice", "Taxes")!!
        fake.addFolderLink("projects-alice", proj, "alice", taxes, "Taxes 2026")
        ctl.refresh()
        val s = ctl.state.value
        assertEquals(listOf("Taxes 2026"), s.links.map { it.label })
        assertTrue(s.links.single().available)
        assertTrue(s.entries.none { it.item.name == "Taxes" }, "a link is not an entry of the folder")
        ctl.openLink(s.links.single())
        assertEquals(listOf("projects-alice", "projects-alice", "alice"), ctl.state.value.crumbs.map { it.space })
        assertEquals(listOf("2026"), ctl.state.value.entries.map { it.item.name }, "the real Taxes folder")
        assertTrue(ctl.state.value.links.isEmpty(), "not a project folder: no links asked for")
        assertTrue(ctl.back()); assertEquals("Acme", ctl.current?.title, "Back returns to the project")
    }

    @Test fun anUnavailableLinkIsLastAndOpensNothing() = runTest {
        val proj = openProject()
        val taxes = fake.idOf("alice", "Taxes")!!
        val notes = fake.idOf("alice", "Notes")!!
        fake.addFolderLink("projects-alice", proj, "alice", taxes, "Taxes")
        fake.addFolderLink("projects-alice", proj, "alice", notes, "Notes")
        fake.unreadable.add(taxes)
        ctl.refresh()
        val l = ctl.state.value.links
        assertEquals(listOf("Notes", "Taxes"), l.map { it.label }, "available first")
        assertFalse(l.last().available); assertNull(l.last().target)
        val before = ctl.state.value.crumbs
        ctl.openLink(l.last())
        assertEquals(before, ctl.state.value.crumbs)
    }

    @Test fun linksAreOnlyAskedForInProjectsSpaces() = runTest {
        ctl.openSpace(fake.spaces().first { it.name == "alice" })
        ctl.open(ctl.state.value.entries.first { it.item.name == "Taxes" })
        assertTrue("folderLinks" !in fake.callLog)
        assertTrue(ctl.state.value.links.isEmpty())
    }

    @Test fun addAndRemoveALinkThroughTheController() = runTest {
        openProject()
        val dest = Destination("alice", fake.idOf("alice", "Notes"), "Notes", "Notes")
        assertNull(ctl.addLink(dest))
        assertEquals(1, ctl.state.value.links.size)
        assertIs<FilesError.NameExists>(ctl.addLink(dest), "the server refuses a duplicate")
        assertIs<FilesError.BadRequest>(ctl.addLink(Destination("alice", null, "", "alice")), "a whole space is not a folder")
        assertNull(ctl.removeLink(ctl.state.value.links.single()))
        assertTrue(ctl.state.value.links.isEmpty())
    }

    @Test fun aFolderSharedWithThePersonNeedsConfirmation() = runTest {
        openProject()
        fake.apply("bob-shared", listOf(FileOp.Mkdir("op-2", "Plans")))
        val dest = Destination("bob-shared", fake.idOf("bob-shared", "Plans"), "Plans", "Plans")
        assertIs<FilesError.Forbidden>(ctl.addLink(dest))
        assertNull(ctl.addLink(dest, allowShared = true))
    }

    @Test fun aReaderCannotChangeLinksAndTheStateSaysSo() = runTest {
        val proj = openProject()
        fake.addFolderLink("projects-alice", proj, "alice", fake.idOf("alice", "Notes")!!, "Notes")
        ctl.refresh()
        assertTrue(ctl.state.value.linksWritable)
    }

    @Test fun favouritesAreLiveAndUnavailableOnesGoLast() = runTest {
        val taxes = fake.idOf("alice", "Taxes")!!
        val notes = fake.idOf("alice", "Notes")!!
        repo.addFavourite("alice", taxes); repo.addFavourite("alice", notes, "My notes")
        fake.unreadable.add(taxes)
        val f = assertNotNull(repo.favourites())
        assertEquals(listOf("My notes", "Taxes"), f.map { it.label })
        ctl.openTarget(f.first().target!!)
        assertEquals("Notes", ctl.current?.title)
        repo.removeFavourite(f.last().id)
        assertEquals(1, repo.favourites()!!.size)
    }

    @Test fun aFailedReadIsNoLinksNotAnOldAnswer() = runTest {
        val proj = openProject()
        fake.addFolderLink("projects-alice", proj, "alice", fake.idOf("alice", "Notes")!!, "Notes")
        fake.failures.add(FilesError.Unreachable())
        assertNull(repo.links("projects-alice", proj))
        assertEquals(1, repo.links("projects-alice", proj)!!.links.size)
    }

    @Test fun thePickerForLinksOffersEveryReadableSpaceButNeverAProjectsSpace() = runTest {
        val picker = FolderPicker(repo, fake.spaces(), forLink = true)
        assertEquals(setOf("alice", "family", "bob-shared"), picker.writable.map { it.name }.toSet())
    }

    @Test fun theWireFormatIsReadAsTheServerSendsIt() {
        val j = """{"folder":"f1","writable":true,"links":[{"id":3,"label":"Taxes","state":"ok","created_by":"alice","ts":5,
            "target":{"space":"personal-alice","id":"t1","name":"Taxes","parent_name":"Docs","extra":1}},
            {"id":4,"label":"Gone","state":"unavailable","target":null,"ts":6}]}"""
        val r = FilesJson.decodeFromString(LinksResponse.serializer(), j)
        assertTrue(r.links[0].available); assertEquals("Docs", r.links[0].target?.parentName)
        assertFalse(r.links[1].available)
        assertEquals(listOf(true, false), FilesJson.decodeFromString(FavouritesResponse.serializer(),
            """{"favourites":[{"id":1,"label":"a","state":"ok","target":{"space":"s","id":"i","name":"n"}},{"id":2,"label":"b","state":"unavailable"}]}""").favourites.map { it.available })
    }

    @Test fun theGateOffersLinksOnlyWithTheCapability() {
        val without = Capabilities.NATIVE
        val with = Capabilities(without.supported + Capability.FOLDER_LINKS)
        assertFalse(FilesGate.allowed(FilesAction.VIEW_LINKS, without, SpaceRole.OWNER))
        assertTrue(FilesGate.allowed(FilesAction.VIEW_LINKS, with, SpaceRole.READ))
        assertFalse(FilesGate.allowed(FilesAction.ADD_LINK, with, SpaceRole.READ))
        assertTrue(FilesGate.allowed(FilesAction.ADD_LINK, with, SpaceRole.WRITE))
    }
}
