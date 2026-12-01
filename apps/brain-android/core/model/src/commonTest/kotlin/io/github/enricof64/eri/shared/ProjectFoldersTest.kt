// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.history.Citation
import io.github.enricof64.eri.shared.history.HistoryConversation
import io.github.enricof64.eri.shared.history.chatFolders
import io.github.enricof64.eri.shared.history.FileIndex
import io.github.enricof64.eri.shared.history.FilePreview
import io.github.enricof64.eri.shared.history.FolderItem
import io.github.enricof64.eri.shared.history.FolderListing
import io.github.enricof64.eri.shared.history.FolderPicker
import io.github.enricof64.eri.shared.history.FolderProvider
import io.github.enricof64.eri.shared.history.HistoryMessage
import io.github.enricof64.eri.shared.history.HistoryProject
import io.github.enricof64.eri.shared.history.KnowledgeFolder
import io.github.enricof64.eri.shared.history.ProjectFiles
import io.github.enricof64.eri.shared.history.ProjectPatch
import io.github.enricof64.eri.shared.history.ReindexStatus
import io.github.enricof64.eri.shared.history.hasNextcloud
import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.shared.model.ServerMessage
import io.github.enricof64.eri.shared.model.WsCodec
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

class ProjectFoldersTest {

    private fun listing(path: String, vararg names: String, parent: String? = null) = FolderListing(
        configured = true, path = path, parent = parent,
        folders = names.map { FolderItem(it, FolderPicker.normalize("$path/$it")) },
    )

    @Test fun normalizeAndParents() {
        assertEquals("/", FolderPicker.normalize(""))
        assertEquals("/Work/Client X", FolderPicker.normalize("Work//Client X/"))
        assertEquals("/Work", FolderPicker.normalize("/Work/../"))
        assertNull(FolderPicker.parentOf("/"))
        assertEquals("/", FolderPicker.parentOf("/Work"))
        assertEquals("/Work", FolderPicker.parentOf("/Work/Client"))
        assertEquals(listOf("/" to "/", "Work" to "/Work", "Client" to "/Work/Client"), FolderPicker.breadcrumbs("/Work/Client"))
    }

    @Test fun browseLoadsAndSortsAndIgnoresStaleAnswers() {
        var s = FolderPicker.start(owner = null, selected = emptyList())
        assertTrue(s.loading)
        s = FolderPicker.loaded(s, "/", "", listing("/", "beta", "Alpha"))
        assertEquals(true, s.configured)
        assertEquals(listOf("Alpha", "beta"), s.folders.map { it.name })
        assertFalse(s.loading)

        s = FolderPicker.browse(s, "/Alpha")
        assertEquals("/Alpha", s.path)
        // the answer for "/" arrives late: ignored
        val stale = FolderPicker.loaded(s, "/", "", listing("/", "Other"))
        assertEquals(s, stale)
        s = FolderPicker.loaded(s, "/Alpha", "", listing("/Alpha", "Sub", parent = "/"))
        assertEquals("/", s.parent)
        assertEquals(listOf("Sub"), s.folders.map { it.name })

        s = FolderPicker.up(s)
        assertEquals("/", s.path)
        assertTrue(s.loading)
    }

    @Test fun searchKeepsPathAndFailsCleanly() {
        var s = FolderPicker.loaded(FolderPicker.start(null, emptyList()), "/", "", listing("/", "Work"))
        s = FolderPicker.search(s, "cli")
        assertTrue(s.searching)
        s = FolderPicker.loaded(s, "/", "cli", FolderListing(configured = true, path = "/",
            folders = listOf(FolderItem("Client X", "/Work/Client X"))))
        assertEquals("/Work/Client X", s.folders.single().path)
        s = FolderPicker.failed(s, "/", "cli", "boom")
        assertEquals("boom", s.error)
        assertTrue(s.folders.isEmpty())
        // clearing the search goes back to browsing
        s = FolderPicker.browse(s, s.path)
        assertFalse(s.searching)
        assertNull(s.error)
    }

    @Test fun chooseRemoveNoDuplicatesAndMaxFive() {
        var s = FolderPicker.start(null, listOf(KnowledgeFolder(path = "/A"), KnowledgeFolder(path = "/A/")))
        assertEquals(1, s.selected.size)
        s = FolderPicker.choose(s, "A")
        assertEquals(1, s.selected.size)
        for (p in listOf("/B", "/C", "/D", "/E", "/F")) s = FolderPicker.choose(s, p)
        assertEquals(FolderPicker.MAX, s.selected.size)
        assertTrue(s.full)
        assertFalse(s.isSelected("/F"))
        s = FolderPicker.remove(s, "/C/")
        assertEquals(listOf("/A", "/B", "/D", "/E"), s.selected.map { it.path })
        s = FolderPicker.browse(s, "/G")
        s = FolderPicker.choose(s)
        assertTrue(s.isSelected("/G"))
        assertEquals("nextcloud", s.selected.last().provider)
    }

    @Test fun notConfiguredOwner() {
        val s = FolderPicker.loaded(FolderPicker.start("family", emptyList()), "/", "", FolderListing(configured = false))
        assertEquals(false, s.configured)
        assertEquals("family", s.owner)
    }

    @Test fun wireFormats() {
        val p = BrainJson.decodeFromString(HistoryProject.serializer(),
            """{"id":"p","name":"X","knowledge_folders":[{"provider":"nextcloud","path":"/Work/Client X"}]}""")
        assertEquals("Client X", p.knowledgeFolders.single().name)
        assertTrue(BrainJson.decodeFromString(HistoryProject.serializer(), """{"id":"p"}""").knowledgeFolders.isEmpty())
        // null = unchanged: not sent; empty list = unlink
        assertFalse("knowledge_folders" in BrainJson.encodeToString(ProjectPatch.serializer(), ProjectPatch(name = "n")))
        assertTrue(""""knowledge_folders":[]""" in BrainJson.encodeToString(ProjectPatch.serializer(), ProjectPatch(knowledgeFolders = emptyList())))

        val m = BrainJson.decodeFromString(HistoryMessage.serializer(),
            """{"id":"m","role":"assistant","citations":[{"title":"offer.pdf","path":"/Work/offer.pdf","link":"https://cloud.example/x"},{"path":"/Work/a.md"}]}""")
        assertEquals(listOf("offer.pdf", "a.md"), m.citations.map { it.label })

        val done = WsCodec.decodeServer("""{"type":"done","turn_id":"t","citations":[{"title":"a","path":"/a"}]}""") as ServerMessage.Done
        assertEquals("/a", done.citations.single().path)

        val files = BrainJson.decodeFromString(ProjectFiles.serializer(),
            """{"configured":true,"folders":[{"index":0,"provider":"nextcloud","path":"/W"}],"folder":0,"path":"/W",
               "entries":[{"name":"d","path":"/W/d","is_dir":true},{"name":"f.txt","path":"/W/f.txt","size":12,"modified":1700000000}]}""")
        assertTrue(files.entries[0].isDir)
        assertEquals(1700000000.0, files.entries[1].modifiedEpoch)

        val st = BrainJson.decodeFromString(ReindexStatus.serializer(),
            """{"status":"running","skipped":[{"name":"scan.pdf","reason":"nightly"}],"retry_after":120}""")
        assertTrue(st.running)
        assertEquals(1, st.skipped.size)
    }

    @Test
    fun serverFoldersArePickedApartFromNextcloudOnes() {
        var s = FolderPicker.start("alice", listOf(KnowledgeFolder(path = "/repo")))
        s = FolderPicker.loaded(s, "/", "", FolderListing(configured = true, path = "/", providers = listOf(
            FolderProvider("nextcloud", true), FolderProvider("local", true))))
        assertEquals(listOf("nextcloud", "local"), s.providers)
        assertEquals(s, FolderPicker.switchProvider(s, "dropbox"))
        s = FolderPicker.switchProvider(s, KnowledgeFolder.PROVIDER_LOCAL)
        assertEquals("local", s.provider)
        assertEquals("/", s.path)
        assertTrue(s.loading)
        // a late Nextcloud answer does not land in the server listing
        assertEquals(s, FolderPicker.loaded(s, "/", "", FolderListing(configured = true, path = "/",
            folders = listOf(FolderItem("Work", "/Work")))))
        assertEquals(s, FolderPicker.choose(s, "/"))            // never a whole root
        assertFalse(s.isSelected("/repo"))                     // same path, other provider
        s = FolderPicker.choose(s, "/projects/repo")
        assertEquals(KnowledgeFolder("local", "/projects/repo"), s.selected.last())
        assertTrue(s.selected.last().isLocal)
        s = FolderPicker.remove(s, KnowledgeFolder("nextcloud", "/repo"))
        assertEquals(listOf(KnowledgeFolder("local", "/projects/repo")), s.selected)
        assertFalse(s.selected.hasNextcloud())
    }

    @Test
    fun fileIndexAndPreviewDecode() {
        val f = BrainJson.decodeFromString(ProjectFiles.serializer(), """{"provider":"nextcloud","entries":[
            {"name":"a.pdf","path":"/W/a.pdf","index":{"status":"stale","indexed_at":"2026-10-01T08:00:00+00:00"}},
            {"name":"b","path":"/W/b","is_dir":true}]}""")
        assertEquals(FileIndex.STALE, f.entries[0].index?.status)
        assertEquals("2026-10-01", f.entries[0].index?.day)
        assertEquals(null, f.entries[1].index)
        val p = BrainJson.decodeFromString(FilePreview.serializer(),
            """{"name":"a.pdf","text":"x","text_source":"rag","provider":"local","index":{"status":"indexed"}}""")
        assertEquals("rag", p.textSource)
        assertEquals("local", p.provider)
        val c = BrainJson.decodeFromString(Citation.serializer(), """{"title":"x","path":"/p/x"}""")
        assertEquals("nextcloud", c.provider)
    }

    @Test
    fun chatFoldersPutTheProjectFirstAndDropDuplicates() {
        val p = HistoryProject("p", knowledgeFolders = listOf(KnowledgeFolder(path = "/Work")))
        val own = listOf(KnowledgeFolder(path = "/work/"), KnowledgeFolder("local", "/code/repo"))
        val l = chatFolders(p, own)
        assertEquals(listOf("/Work" to true, "/code/repo" to false), l.map { it.folder.path to it.fromProject })
        assertTrue(chatFolders(p.copy(system = true), emptyList()).isEmpty())
        assertEquals(listOf("/a"), chatFolders(null, listOf(KnowledgeFolder(path = "a"))).map { it.folder.path })
        val c = BrainJson.decodeFromString(HistoryConversation.serializer(),
            """{"id":"c1","knowledge_folders":[{"provider":"local","path":"/code/repo"}]}""")
        assertEquals(KnowledgeFolder("local", "/code/repo"), c.knowledgeFolders.single())
        assertTrue(BrainJson.decodeFromString(HistoryConversation.serializer(), """{"id":"c2"}""").knowledgeFolders.isEmpty())
    }

    @Test
    fun pickerShowsANotConnectedSourceAndMovesByItselfOnlyFirst() {
        var s = FolderPicker.start("alice", emptyList())
        s = FolderPicker.loaded(s, "/", "", FolderListing(configured = false, path = "/", providers = listOf(
            FolderProvider("nextcloud", false), FolderProvider("local", true))))
        assertEquals(listOf("nextcloud" to false, "local" to true), s.tabs)
        assertEquals(false, s.configured)
        assertEquals("local", FolderPicker.autoProvider(s))
        s = FolderPicker.switchProvider(s, "local", auto = true)
        // the user picks the not connected one: allowed, and no automatic move afterwards
        s = FolderPicker.switchProvider(s, "nextcloud")
        assertEquals("nextcloud", s.provider)
        s = FolderPicker.loaded(s, "/", "", FolderListing(configured = false, path = "/", providers = listOf(
            FolderProvider("nextcloud", false), FolderProvider("local", true))))
        assertNull(FolderPicker.autoProvider(s))
        assertEquals(false, s.configured)
    }
}
