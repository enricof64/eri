// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.data.ProjectFolderSource
import io.github.enricof64.eri.chat.projects.ProjectFoldersEvent
import io.github.enricof64.eri.chat.projects.ProjectFoldersViewModel
import io.github.enricof64.eri.shared.history.FilePreview
import io.github.enricof64.eri.shared.history.FolderItem
import io.github.enricof64.eri.shared.history.FolderListing
import io.github.enricof64.eri.shared.history.FolderProvider
import io.github.enricof64.eri.shared.history.FolderScope
import io.github.enricof64.eri.shared.history.HistoryProject
import io.github.enricof64.eri.shared.history.KnowledgeFolder
import io.github.enricof64.eri.shared.history.ProjectFileEntry
import io.github.enricof64.eri.shared.history.ProjectFiles
import io.github.enricof64.eri.shared.history.ProjectFolderRef
import io.github.enricof64.eri.shared.history.ReindexStatus
import io.github.enricof64.eri.shared.history.SaveToProjectRequest
import io.github.enricof64.eri.shared.history.SaveToProjectResult
import io.github.enricof64.eri.shared.net.BrainApiException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.launch
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.UnconfinedTestDispatcher
import kotlinx.coroutines.test.advanceTimeBy
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.setMain
import kotlin.test.AfterTest
import kotlin.test.BeforeTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertIs
import kotlin.test.assertNull
import kotlin.test.assertTrue

// Fictional data only.

class FakeProjectFolders : ProjectFolderSource {
    var configured = true
    val folderCalls = mutableListOf<Triple<String?, String?, String?>>()
    val saves = mutableListOf<SaveToProjectRequest>()
    var reindexStatuses = ArrayDeque(listOf(ReindexStatus("running"), ReindexStatus("done", queued = 2, unchanged = 1)))
    var rateLimited = false
    val tree = mapOf(
        "/" to listOf("Work", "Home"),
        "/Work" to listOf("Client Alpha", "Client Beta"),
    )

    val providerCalls = mutableListOf<String?>()
    val previewProviders = mutableListOf<String?>()
    var serverFolders = false

    override suspend fun folders(owner: String?, path: String?, query: String?, provider: String?): FolderListing {
        folderCalls += Triple(owner, path, query)
        providerCalls += provider
        val providers = listOf(FolderProvider("nextcloud", configured)) +
            (if (serverFolders) listOf(FolderProvider("local", true)) else emptyList())
        if (provider == "local") {
            return FolderListing(provider = "local", configured = true, path = path ?: "/", providers = providers,
                folders = if ((path ?: "/") == "/") listOf(FolderItem("projects", "/projects")) else emptyList())
        }
        if (!configured) return FolderListing(configured = false, providers = providers)
        val p = path ?: "/"
        if (query != null) {
            return FolderListing(configured = true, path = p, providers = providers,
                folders = tree.flatMap { (k, v) -> v.map { FolderItem(it, (if (k == "/") "" else k) + "/" + it) } }
                    .filter { it.name.contains(query, ignoreCase = true) })
        }
        return FolderListing(configured = true, path = p, parent = if (p == "/") null else "/", providers = providers,
            folders = tree[p].orEmpty().map { FolderItem(it, (if (p == "/") "" else p) + "/" + it) })
    }

    val scopes = mutableListOf<FolderScope>()

    override suspend fun files(scope: FolderScope, folder: Int?, path: String?) = ProjectFiles(
        configured = true,
        folders = listOf(ProjectFolderRef(0, "nextcloud", "/Work/Client Alpha")),
        folder = folder ?: 0,
        path = path ?: "/Work/Client Alpha",
        entries = if (path == null) listOf(
            ProjectFileEntry("offer.md", "/Work/Client Alpha/offer.md", size = 10),
            ProjectFileEntry("Drafts", "/Work/Client Alpha/Drafts", isDir = true),
        ) else listOf(ProjectFileEntry("draft.txt", "$path/draft.txt")),
    ).also { scopes += scope }

    override suspend fun preview(scope: FolderScope, path: String, provider: String?) = FilePreview(name = path.substringAfterLast('/'), path = path, kind = "text", text = "hello")
        .also { previewProviders += provider; scopes += scope }

    override suspend fun reindex(scope: FolderScope): ReindexStatus {
        if (rateLimited) throw BrainApiException(429, "projects.reindex_rate_limited", "wait")
        return ReindexStatus("running")
    }

    override suspend fun reindexStatus(scope: FolderScope) = reindexStatuses.removeFirstOrNull() ?: ReindexStatus("idle")

    override suspend fun saveToProject(conversationId: String, messageId: String, body: SaveToProjectRequest): SaveToProjectResult {
        saves += body
        return if (body.dryRun) SaveToProjectResult("/Work/Client Alpha", "Answer.md", exists = true)
        else SaveToProjectResult("/Work/Client Alpha", body.filename ?: "Answer (2).md", saved = true)
    }
}

@OptIn(ExperimentalCoroutinesApi::class)
class ProjectFoldersViewModelTest {
    private val dispatcher = StandardTestDispatcher()

    @BeforeTest fun setUp() = Dispatchers.setMain(dispatcher)
    @AfterTest fun tearDown() = Dispatchers.resetMain()

    private fun vm(src: ProjectFolderSource) = ProjectFoldersViewModel(src, { it.message ?: "error" }, searchDebounceMs = 300, reindexPollMs = 1000)

    private fun TestScope.events(vm: ProjectFoldersViewModel): MutableList<ProjectFoldersEvent> {
        val out = mutableListOf<ProjectFoldersEvent>()
        backgroundScope.launch(UnconfinedTestDispatcher(testScheduler)) { vm.events.collect { out += it } }
        return out
    }

    @Test fun configuredIsAskedOncePerOwner() = runTest(dispatcher) {
        val src = FakeProjectFolders().apply { configured = false }
        val vm = vm(src)
        vm.checkConfigured("family")
        vm.checkConfigured("family")
        advanceUntilIdle()
        vm.checkConfigured("family")
        advanceUntilIdle()
        assertEquals(false, vm.state.value.isConfigured("family"))
        assertNull(vm.state.value.isConfigured(null))
        assertEquals(1, src.folderCalls.size)
    }

    @Test fun pickerBrowsesSearchesWithDebounceAndReturnsTheChoice() = runTest(dispatcher) {
        val src = FakeProjectFolders()
        val vm = vm(src)
        vm.openPicker(null, listOf(KnowledgeFolder(path = "/Home")))
        advanceUntilIdle()
        assertEquals(listOf("Home", "Work"), vm.state.value.picker!!.folders.map { it.name })
        vm.pickerBrowse("/Work")
        advanceUntilIdle()
        assertEquals("/", vm.state.value.picker!!.parent)
        vm.pickerChoose("/Work/Client Alpha")

        val before = src.folderCalls.size
        vm.pickerSearch("cl")
        vm.pickerSearch("client b")
        advanceTimeBy(100)
        assertEquals(before, src.folderCalls.size)     // still debouncing
        advanceUntilIdle()
        assertEquals(before + 1, src.folderCalls.size)
        assertEquals("client b", src.folderCalls.last().third)
        assertEquals(listOf("/Work/Client Beta"), vm.state.value.picker!!.folders.map { it.path })

        vm.pickerSearch("")                          // back to browsing the same folder
        advanceUntilIdle()
        assertFalse(vm.state.value.picker!!.searching)
        assertEquals("/Work", vm.state.value.picker!!.path)

        val chosen = vm.closePicker()
        assertEquals(listOf("/Home", "/Work/Client Alpha"), chosen.map { it.path })
        assertNull(vm.state.value.picker)
    }

    @Test fun filesOpenSubFolderUpAndPreview() = runTest(dispatcher) {
        val vm = vm(FakeProjectFolders().apply { reindexStatuses = ArrayDeque() })
        vm.openFiles(HistoryProject("p1", name = "Alpha"))
        advanceUntilIdle()
        var f = vm.state.value.files!!
        assertEquals(listOf("Drafts", "offer.md"), f.entries.map { it.name })   // folders first
        assertFalse(f.inSubFolder)
        vm.openPath("/Work/Client Alpha/Drafts")
        advanceUntilIdle()
        f = vm.state.value.files!!
        assertTrue(f.inSubFolder)
        assertEquals("draft.txt", f.entries.single().name)
        vm.up()
        advanceUntilIdle()
        assertFalse(vm.state.value.files!!.inSubFolder)

        vm.preview("p1", "/Work/Client Alpha/offer.md")
        advanceUntilIdle()
        assertEquals("hello", vm.state.value.preview!!.preview!!.text)
        vm.closeFiles()
        assertNull(vm.state.value.files)
        assertNull(vm.state.value.preview)
    }

    @Test fun reindexStartsPollsUntilDoneAndReportsRateLimit() = runTest(dispatcher) {
        val src = FakeProjectFolders().apply { reindexStatuses = ArrayDeque(listOf(ReindexStatus("idle"))) }
        val vm = vm(src)
        val ev = events(vm)
        vm.openFiles(HistoryProject("p1", name = "Alpha"))
        advanceUntilIdle()
        src.reindexStatuses = ArrayDeque(listOf(ReindexStatus("running"), ReindexStatus("done", queued = 2, unchanged = 1)))
        vm.startReindex()
        advanceUntilIdle()
        val st = vm.state.value.files!!.reindex!!
        assertEquals("done", st.status)
        assertEquals(2, st.queued)
        assertIs<ProjectFoldersEvent.ReindexStarted>(ev.single())

        src.rateLimited = true
        vm.startReindex()
        advanceUntilIdle()
        assertIs<ProjectFoldersEvent.Failed>(ev.last())
        assertFalse(vm.state.value.files!!.reindexStarting)
    }

    @Test fun saveIsADryRunFirstThenTheConfirmedWrite() = runTest(dispatcher) {
        val src = FakeProjectFolders()
        val vm = vm(src)
        val ev = events(vm)
        vm.prepareSave("c1", "m1")
        vm.confirmSave()                     // ignored while the dry run is loading
        advanceUntilIdle()
        val sv = vm.state.value.save!!
        assertEquals("Answer.md", sv.filename)
        assertTrue(sv.exists)
        assertEquals(listOf(true), src.saves.map { it.dryRun })

        vm.setSaveFilename("  Notes.md ")
        vm.confirmSave()
        advanceUntilIdle()
        assertNull(vm.state.value.save)
        assertEquals("Notes.md", src.saves.last().filename)
        assertFalse(src.saves.last().dryRun)
        val saved = assertIs<ProjectFoldersEvent.Saved>(ev.single())
        assertEquals("Notes.md", saved.filename)
    }

    @Test fun serverFoldersPickerAndPreviewProvider() = runTest(dispatcher) {
        val src = FakeProjectFolders().apply { configured = false; serverFolders = true }
        val vm = vm(src)
        vm.checkConfigured("alice")
        advanceUntilIdle()
        assertEquals(true, vm.state.value.isConfigured("alice"))      // Nextcloud missing, server folders there
        vm.openPicker("alice", emptyList())
        advanceUntilIdle()
        assertEquals(listOf("local"), vm.state.value.picker!!.providers)
        vm.pickerProvider("local")
        advanceUntilIdle()
        assertEquals("local", src.providerCalls.last())
        assertEquals(listOf("projects"), vm.state.value.picker!!.folders.map { it.name })
        vm.pickerChoose("/projects")
        assertEquals(listOf(KnowledgeFolder("local", "/projects")), vm.closePicker())
        vm.preview("p1", "/projects/README.md", "local")
        advanceUntilIdle()
        assertEquals("local", src.previewProviders.last())
    }

    @Test fun aChatsFilesUseTheConversationScope() = runTest(dispatcher) {
        val src = FakeProjectFolders().apply { reindexStatuses = ArrayDeque() }
        val vm = vm(src)
        vm.openFiles(FolderScope.conversation("c1"), "Garden chat")
        advanceUntilIdle()
        assertEquals(FolderScope.conversation("c1"), vm.state.value.files!!.scope)
        assertEquals("Garden chat", vm.state.value.files!!.projectName)
        vm.preview(FolderScope.conversation("c1"), "/Work/Client Alpha/offer.md")
        advanceUntilIdle()
        assertTrue(src.scopes.all { it == FolderScope.conversation("c1") })
    }

    @Test fun theProjectPanelListsTheSelectedFolder() = runTest(dispatcher) {
        val src = FakeProjectFolders()
        val vm = vm(src)
        vm.loadPanel(FolderScope.project("p1"), 0)
        assertTrue(vm.state.value.panel!!.loading)
        advanceUntilIdle()
        val p = vm.state.value.panel!!
        assertFalse(p.loading)
        assertEquals(listOf("Drafts", "offer.md"), p.entries.map { it.name })
        // a directory opens the full screen at that path
        vm.openFiles(HistoryProject("p1", name = "Alpha"), 0, "/Work/Client Alpha/Drafts")
        advanceUntilIdle()
        assertEquals("draft.txt", vm.state.value.files!!.entries.single().name)
    }

    @Test fun aNotConnectedNextcloudIsShownWhenTheUserPicksIt() = runTest(dispatcher) {
        val src = FakeProjectFolders().apply { configured = false; serverFolders = true }
        val vm = vm(src)
        vm.openPicker("alice", emptyList())
        advanceUntilIdle()
        var p = vm.state.value.picker!!
        assertEquals("local", p.provider)                     // moved by itself to the source that works
        assertEquals(listOf("nextcloud" to false, "local" to true), p.tabs)
        vm.pickerProvider("nextcloud")                        // the user asks for Nextcloud: it stays, not configured
        advanceUntilIdle()
        p = vm.state.value.picker!!
        assertEquals("nextcloud", p.provider)
        assertEquals(false, p.configured)
        assertFalse(p.loading)
    }
}
