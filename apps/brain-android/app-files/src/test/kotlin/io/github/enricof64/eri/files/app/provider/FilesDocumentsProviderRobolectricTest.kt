// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files.app.provider

import android.content.Context
import android.content.Intent
import android.content.pm.ProviderInfo
import android.database.Cursor
import android.graphics.Point
import android.os.ParcelFileDescriptor
import android.provider.DocumentsContract
import android.provider.DocumentsContract.Document
import android.provider.DocumentsContract.Root
import io.github.enricof64.eri.files.FakeBackend
import io.github.enricof64.eri.files.FileItem
import io.github.enricof64.eri.files.FilesBackend
import io.github.enricof64.eri.files.FilesError
import io.github.enricof64.eri.files.FilesRepository
import io.github.enricof64.eri.files.FilesSchema
import io.github.enricof64.eri.files.FolderPage
import io.github.enricof64.eri.files.IncomingFile
import io.github.enricof64.eri.files.LocalFileIndex
import io.github.enricof64.eri.files.MemoryUploadStore
import io.github.enricof64.eri.files.Pin
import io.github.enricof64.eri.files.SqlFilesCache
import io.github.enricof64.eri.files.SqlPinStore
import io.github.enricof64.eri.files.UploadManager
import io.github.enricof64.eri.files.UploadRequest
import io.github.enricof64.eri.files.UploadState
import io.github.enricof64.eri.filesui.AndroidIncomingFiles
import io.github.enricof64.eri.filesui.AndroidLocalFileHost
import io.github.enricof64.eri.filesui.FilesEnv
import io.github.enricof64.eri.store.SqlDb
import io.github.enricof64.eri.store.openAndroidSqlDb
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.runBlocking
import org.junit.After
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.annotation.Config
import java.io.File
import java.io.FileInputStream
import java.io.FileNotFoundException
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertNotNull
import kotlin.test.assertTrue

/** The provider itself, called the way the system calls it, over a fake server with invented data and the real local-copy logic. */
@RunWith(RobolectricTestRunner::class)
@Config(application = android.app.Application::class, sdk = [34])
class FilesDocumentsProviderRobolectricTest {
    private lateinit var context: Context
    private lateinit var db: SqlDb
    private lateinit var fake: FakeBackend
    private lateinit var net: Flaky
    private lateinit var deps: FakeDeps
    private lateinit var provider: FilesDocumentsProvider
    private val store = MemoryUploadStore()
    private var clock = 1_800_000_000_000L

    /** The fake server that can be unplugged. */
    private class Flaky(val inner: FakeBackend) : FilesBackend by inner {
        @Volatile var offline = false
        private fun gate() { if (offline) throw FilesError.Unreachable("offline") }
        override suspend fun spaces() = gate().let { inner.spaces() }
        override suspend fun listFolder(space: String, parent: String?, after: String?, limit: Int): FolderPage = gate().let { inner.listFolder(space, parent, after, limit) }
        override suspend fun item(space: String, id: String) = gate().let { inner.item(space, id) }
        override suspend fun readContentOf(space: String, id: String, etag: String, offset: Long, length: Long?) = gate().let { inner.readContentOf(space, id, etag, offset, length) }
        override suspend fun readContent(space: String, id: String, offset: Long, length: Long?) = gate().let { inner.readContent(space, id, offset, length) }
        override suspend fun thumbnail(space: String, id: String, size: Int) = gate().let { inner.thumbnail(space, id, size) }
        override suspend fun searchNames(query: String, space: String?, limit: Int) = gate().let { inner.searchNames(query, space, limit) }
    }

    private inner class FakeDeps(val envs: MutableMap<String, FilesEnv>, val labels: MutableMap<String, String>) : ProviderDeps {
        override val authority = "test.files.documents"
        override val stagingDir: File get() = File(context.filesDir, "staging-test")
        override fun profiles() = labels.map { ProviderProfile(it.key, it.value) }
        override fun env(profileId: String) = envs[profileId]
        override fun uploadStore(profileId: String) = store.takeIf { profileId in envs }
        override fun queueFile(name: String, staged: File): IncomingFile = AndroidIncomingFiles(context).stage(name) { staged.renameTo(it) }
        override fun kick(profileId: String) {}
        override val changes = MutableStateFlow(listOf<String>())
        override val nowMs: () -> Long = { clock }
    }

    @Before fun setUp() {
        context = RuntimeEnvironment.getApplication()
        db = openAndroidSqlDb(context, "provider-test-${System.nanoTime()}.db", FilesSchema)
        fake = FakeBackend(); net = Flaky(fake)
        deps = FakeDeps(mutableMapOf("p1" to env("p1", net)), mutableMapOf("p1" to "Nova"))
        attach()
    }

    @After fun tearDown() { db.close() }

    private fun env(id: String, backend: FilesBackend): FilesEnv {
        val now = { clock }
        val pins = SqlPinStore(db, id)
        val host = AndroidLocalFileHost(context, LocalFileIndex(db, id, pins), now)
        return FilesEnv(backend, FilesRepository(backend, id, SqlFilesCache(db), now = now), pins, host, now, uploads = UploadManager(backend, store, host.uploadSource()!!, now))
    }

    private fun attach() {
        provider = FilesDocumentsProvider()
        provider.testDeps = deps
        provider.attachInfo(context, ProviderInfo().apply {
            authority = deps.authority; exported = true; grantUriPermissions = true
            readPermission = android.Manifest.permission.MANAGE_DOCUMENTS; writePermission = android.Manifest.permission.MANAGE_DOCUMENTS
        })
    }

    private fun rows(c: Cursor): List<Map<String, String?>> = c.use {
        generateSequence { if (it.moveToNext()) it else null }.map { cur -> cur.columnNames.associateWith { n -> val i = cur.getColumnIndex(n); if (cur.isNull(i)) null else cur.getString(i) } }.toList()
    }

    private fun id(space: String, vararg path: String): String = runBlocking {
        var parent: String? = null
        var last: FileItem? = null
        for (p in path) { last = fake.listFolder(space, parent).items.first { it.name == p }; parent = last.id }
        DocId.encode("p1", space, last!!.id)
    }
    private fun root(space: String) = DocId.rootOf("p1", space)
    private fun children(parent: String): Cursor = provider.queryChildDocuments(parent, null, null as String?)
    /** Reads everything and closes the descriptor. */
    private fun read(pfd: ParcelFileDescriptor) = ParcelFileDescriptor.AutoCloseInputStream(pfd).use { it.readBytes().decodeToString() }
    private fun awaitTrue(ms: Long = 8_000, f: () -> Boolean) { val end = System.currentTimeMillis() + ms; while (!f() && System.currentTimeMillis() < end) Thread.sleep(20) }

    // ---- roots ----

    @Test fun noProfileMeansNoRoots() {
        deps.labels.clear()
        assertEquals(0, provider.queryRoots(null).count)
    }

    @Test fun oneRootPerSpaceOfTheProfileWithFreeSpaceAndNoSummaryForASingleProfile() {
        val r = rows(provider.queryRoots(null))
        assertEquals(setOf("alice", "family", "bob-shared"), r.map { DocId.decodeRoot(it[Root.COLUMN_ROOT_ID])!!.second }.toSet())
        val alice = r.first { DocId.decodeRoot(it[Root.COLUMN_ROOT_ID])!!.second == "alice" }
        assertEquals("Alice", alice[Root.COLUMN_TITLE])
        assertEquals(null, alice[Root.COLUMN_SUMMARY])
        assertEquals(DocId.rootOf("p1", "alice"), alice[Root.COLUMN_DOCUMENT_ID])
        assertTrue(alice[Root.COLUMN_AVAILABLE_BYTES]!!.toLong() in 1..10_000_000)
        assertEquals("10000000", alice[Root.COLUMN_CAPACITY_BYTES])
        val flags = { n: String -> r.first { DocId.decodeRoot(it[Root.COLUMN_ROOT_ID])!!.second == n }[Root.COLUMN_FLAGS]!!.toInt() }
        assertTrue(flags("alice") and Root.FLAG_SUPPORTS_CREATE != 0)
        assertTrue(flags("bob-shared") and Root.FLAG_SUPPORTS_CREATE == 0, "a read-only space is not a save target")
        assertEquals(null, r.first { DocId.decodeRoot(it[Root.COLUMN_ROOT_ID])!!.second == "family" }[Root.COLUMN_CAPACITY_BYTES])
    }

    @Test fun twoProfilesNameTheProfileInTheSummary() {
        deps.envs["p2"] = env("p2", FakeBackend()); deps.labels["p2"] = "Luna"
        val r = rows(provider.queryRoots(null))
        assertEquals(6, r.size)
        assertEquals(setOf("Nova", "Luna"), r.map { it[Root.COLUMN_SUMMARY] }.toSet())
    }

    @Test fun aProfileWithoutAFilesServerHasNoRootsAndADemoIsNeverOffered() {
        deps.labels["p9"] = "Luna"          // listed, but the container has no environment for it
        assertEquals(3, provider.queryRoots(null).count)
    }

    @Test fun theManifestDeclaresAnExportedProtectedProvider() {
        val found = context.packageManager.queryIntentContentProviders(Intent(DocumentsContract.PROVIDER_INTERFACE), 0)
        val p = found.firstOrNull { it.providerInfo.authority.endsWith(".files.documents") }?.providerInfo
        assertNotNull(p, "the DOCUMENTS_PROVIDER intent filter is declared")
        assertTrue(p.exported && p.grantUriPermissions)
        assertEquals(android.Manifest.permission.MANAGE_DOCUMENTS, p.readPermission)
        assertEquals(android.Manifest.permission.MANAGE_DOCUMENTS, p.writePermission)
    }

    // ---- reading ----

    @Test fun aFolderListsItsChildrenFoldersFirstWithDocumentIds() {
        val r = rows(children(root("alice")))
        assertEquals(listOf("Notes", "Taxes"), r.map { it[Document.COLUMN_DISPLAY_NAME] })
        assertTrue(r.all { it[Document.COLUMN_MIME_TYPE] == Document.MIME_TYPE_DIR && DocId.decode(it[Document.COLUMN_DOCUMENT_ID]) != null })
        val files = rows(children(id("alice", "Notes")))
        assertEquals(setOf("shopping.md", "Café menu.txt"), files.map { it[Document.COLUMN_DISPLAY_NAME] }.toSet())
        assertTrue(files.all { it[Document.COLUMN_SIZE]!!.toLong() > 0 })
    }

    @Test fun queryDocumentDescribesAFileAndTheSpaceRoot() {
        val f = rows(provider.queryDocument(id("alice", "Notes", "shopping.md"), null)).single()
        assertEquals("shopping.md", f[Document.COLUMN_DISPLAY_NAME])
        val flags = f[Document.COLUMN_FLAGS]!!.toInt()
        assertTrue(flags and Document.FLAG_SUPPORTS_WRITE != 0 && flags and Document.FLAG_SUPPORTS_DELETE != 0 && flags and Document.FLAG_SUPPORTS_COPY == 0)
        val r = rows(provider.queryDocument(root("alice"), null)).single()
        assertEquals(Document.MIME_TYPE_DIR, r[Document.COLUMN_MIME_TYPE])
    }

    @Test fun aFileOpensForReadingSeekableWithItsContent() {
        val doc = id("alice", "Notes", "shopping.md")
        assertEquals("# Shopping\n- bread\n", read(provider.openDocument(doc, "r", null)))
        // seekable: a viewer may jump around
        ParcelFileDescriptor.AutoCloseInputStream(provider.openDocument(doc, "r", null)).use { s ->
            s.channel.position(2)
            assertEquals('S'.code, s.read())
        }
    }

    @Test fun anOpenedFileOpensAgainOfflineAndANeverOpenedOneDoesNotButSaysSo() {
        val opened = id("alice", "Notes", "shopping.md"); val never = id("alice", "Notes", "Café menu.txt")
        // the person browsed the folder (its list is kept on the phone) and opened one file
        children(id("alice", "Notes")).close()
        provider.openDocument(opened, "r", null).close()
        net.offline = true
        assertEquals("# Shopping\n- bread\n", read(provider.openDocument(opened, "r", null)))
        val e = assertFailsWith<FileNotFoundException> { provider.openDocument(never, "r", null) }
        assertEquals("network", e.message)
    }

    @Test fun aPinnedFileOpensOfflineEvenWhenTheServerCannotDescribeIt() {
        val item = runBlocking { fake.item("alice", fake.listFolder("alice", fake.listFolder("alice").items.first { it.name == "Notes" }.id).items.first { it.name == "shopping.md" }.id) }
        deps.envs.getValue("p1").pins.put(Pin("alice", item.id, item.path!!, item.etag, item.size, clock))
        provider.openDocument(DocId.encode("p1", "alice", item.id), "r", null).close()
        net.offline = true
        assertEquals("# Shopping\n- bread\n", read(provider.openDocument(DocId.encode("p1", "alice", item.id), "r", null)))
    }

    @Test fun aListSeenBeforeStillShowsOfflineWithTheOfflineNote() {
        children(root("alice")).close()
        clock += 7_200_000
        net.offline = true
        // a new provider instance = a fresh process: only the phone's cache is left
        attach()
        val c = children(root("alice"))
        assertEquals(2, c.count)
        assertNotNull(c.extras.getString(DocumentsContract.EXTRA_INFO), "says the list is from the phone")
        c.close()
    }

    @Test fun aListThatWasNeverSeenAndNoServerShowsAnErrorAndNoRows() {
        rows(provider.queryRoots(null))          // the spaces are known (a first run online), no list was ever read
        net.offline = true
        attach()
        val c = children(root("alice"))
        assertEquals(0, c.count)
        assertNotNull(c.extras.getString(DocumentsContract.EXTRA_ERROR))
        c.close()
    }


    @Test fun garbageIdsAreNotFoundAndNeverACrash() {
        for (bad in listOf("", "x", "v1:p1:alice", "v1:nobody:alice:x", "v1:p1:nospace:x")) {
            assertFailsWith<FileNotFoundException>(bad) { provider.queryDocument(bad, null) }
            assertFailsWith<FileNotFoundException>(bad) { provider.openDocument(bad, "r", null) }
        }
        assertFailsWith<FileNotFoundException> { provider.openDocument(root("alice"), "r", null) }
    }

    @Test fun aRemovedProfileFailsCleanly() {
        val doc = id("alice", "Notes", "shopping.md")
        deps.envs.clear(); deps.labels.clear()
        assertFailsWith<FileNotFoundException> { provider.openDocument(doc, "r", null) }
        assertEquals(0, provider.queryRoots(null).count)
    }

    // ---- thumbnails ----

    @Test fun aThumbnailOfAnImageComesFromTheServerAndIsKept() {
        val doc = id("alice", "Taxes", "2026", "receipt-garage.png")
        assertTrue(rows(provider.queryDocument(doc, null)).single()[Document.COLUMN_FLAGS]!!.toInt() and Document.FLAG_SUPPORTS_THUMBNAIL != 0)
        provider.openDocumentThumbnail(doc, Point(200, 200), null).use { afd -> assertEquals("thumb:256", FileInputStream(afd.fileDescriptor).readBytes().decodeToString()) }
        net.offline = true
        provider.openDocumentThumbnail(doc, Point(200, 200), null).close()     // the kept one
    }

    @Test fun aTextFileHasNoThumbnail() {
        assertFailsWith<FileNotFoundException> { provider.openDocumentThumbnail(id("alice", "Notes", "shopping.md"), Point(100, 100), null) }
    }

    // ---- writing ----

    @Test fun createDocumentMakesAnEmptyFileWithAUniqueNameAndAFolder() {
        val doc = provider.createDocument(root("alice"), "text/plain", "todo.txt")
        val item = runBlocking { fake.item("alice", DocId.decode(doc)!!.item) }
        assertEquals("todo.txt", item.name); assertEquals(0L, item.size)
        val again = provider.createDocument(root("alice"), "text/plain", "todo.txt")
        assertEquals("todo (2).txt", runBlocking { fake.item("alice", DocId.decode(again)!!.item) }.name)
        val dir = provider.createDocument(root("alice"), Document.MIME_TYPE_DIR, "Ideas")
        assertTrue(runBlocking { fake.item("alice", DocId.decode(dir)!!.item) }.isDir)
        // a sub-folder
        val inNotes = provider.createDocument(id("alice", "Notes"), "application/octet-stream", "draft.bin")
        assertEquals("Notes/draft.bin", runBlocking { fake.item("alice", DocId.decode(inNotes)!!.item) }.path)
    }

    @Test fun aReadOnlySpaceRefusesEveryWrite() {
        val doc = id("bob-shared", "Garden", "plan.md")
        assertFailsWith<FileNotFoundException> { provider.createDocument(root("bob-shared"), "text/plain", "x.txt") }
        assertFailsWith<FileNotFoundException> { provider.openDocument(doc, "w", null) }
        assertFailsWith<FileNotFoundException> { provider.deleteDocument(doc) }
        assertFailsWith<FileNotFoundException> { provider.renameDocument(doc, "y.md") }
        val flags = rows(provider.queryDocument(doc, null)).single()[Document.COLUMN_FLAGS]!!.toInt()
        assertEquals(0, flags and (Document.FLAG_SUPPORTS_WRITE or Document.FLAG_SUPPORTS_DELETE or Document.FLAG_SUPPORTS_RENAME or Document.FLAG_SUPPORTS_MOVE))
    }

    @Test fun deleteGoesToTheTrashAndRenameKeepsTheId() {
        val doc = id("alice", "Notes", "shopping.md")
        assertEquals(null, provider.renameDocument(doc, "groceries.md"))
        assertEquals("groceries.md", rows(provider.queryDocument(doc, null)).single()[Document.COLUMN_DISPLAY_NAME])
        provider.deleteDocument(doc)
        val trash = runBlocking { fake.trash("alice") }
        assertTrue(trash.any { it.path.endsWith("groceries.md") }, "restorable from the trash")
        assertFailsWith<FileNotFoundException> { provider.queryDocument(doc, null) }
    }

    @Test fun moveWorksInsideOneSpaceAndNotBetweenSpaces() {
        val doc = id("alice", "Notes", "shopping.md")
        assertEquals(doc, provider.moveDocument(doc, id("alice", "Notes"), id("alice", "Taxes")))
        assertEquals("Taxes/shopping.md", runBlocking { fake.item("alice", DocId.decode(doc)!!.item) }.path)
        assertFailsWith<UnsupportedOperationException> { provider.moveDocument(doc, id("alice", "Taxes"), root("family")) }
        assertFailsWith<UnsupportedOperationException> { provider.copyDocument(doc, root("alice")) }
    }

    @Test fun anEditSavedThroughTheProviderIsTheNextVersionOfTheSameFile() {
        val doc = id("alice", "Notes", "shopping.md")
        val before = runBlocking { fake.item("alice", DocId.decode(doc)!!.item) }
        val pfd = provider.openDocument(doc, "w", null)
        ParcelFileDescriptor.AutoCloseOutputStream(pfd).use { it.write("# Shopping\n- bread\n- milk\n".encodeToByteArray()) }
        awaitTrue { store.load().isNotEmpty() }
        val job = store.load().single()
        assertEquals(false, job.request.createOnly)
        assertEquals(before.contentRev, job.request.baseContentRev)
        runBlocking { deps.envs.getValue("p1").uploads!!.drain() }
        assertEquals(UploadState.DONE, store.get(job.localId)!!.state)
        assertEquals("# Shopping\n- bread\n- milk\n", runBlocking { fake.readContent("alice", before.id) }.decodeToString())
        assertEquals(before.contentRev + 1, runBlocking { fake.item("alice", before.id) }.contentRev)
    }

    @Test fun anEditOverANewerVersionBecomesAConflictCopyAndTheOriginalIsUntouched() {
        val doc = id("alice", "Notes", "shopping.md")
        val item = runBlocking { fake.item("alice", DocId.decode(doc)!!.item) }
        val pfd = provider.openDocument(doc, "w", null)
        // another device replaces the file while the editor is open
        runBlocking {
            val h = fake.openUpload("alice", UploadRequest("00000000-0000-4000-8000-000000000001", item.path!!, 5, createOnly = false, baseContentRev = item.contentRev, basePlaceRev = item.placeRev))
            fake.appendUpload("alice", h.id, 0, "other".encodeToByteArray()); fake.commitUpload("alice", h.id)
        }
        ParcelFileDescriptor.AutoCloseOutputStream(pfd).use { it.write("mine".encodeToByteArray()) }
        awaitTrue { store.load().isNotEmpty() }
        val job = store.load().single()
        assertTrue(job.request.createOnly, "a copy, never an overwrite")
        assertEquals("Notes/shopping (conflict Android 2027-01-15).md", job.request.path)
        runBlocking { deps.envs.getValue("p1").uploads!!.drain() }
        assertEquals("other", runBlocking { fake.readContent("alice", item.id) }.decodeToString())
        val notes = runBlocking { fake.listFolder("alice", fake.listFolder("alice").items.first { it.name == "Notes" }.id).items }
        val copy = notes.first { it.name.contains("conflict") }
        assertEquals("mine", runBlocking { fake.readContent("alice", copy.id) }.decodeToString())
    }

    @Test fun anEditSavedWhileOfflineBecomesACopyNeverABlindOverwrite() {
        val doc = id("alice", "Notes", "shopping.md")
        val pfd = provider.openDocument(doc, "rw", null)
        net.offline = true
        ParcelFileDescriptor.AutoCloseOutputStream(pfd).use { it.write("added".encodeToByteArray()) }
        awaitTrue { store.load().isNotEmpty() }
        assertTrue(store.load().single().request.createOnly)
    }

    @Test fun aWriterThatOnlyReadsUploadsNothing() {
        val pfd = provider.openDocument(id("alice", "Notes", "shopping.md"), "rw", null)
        pfd.close()
        Thread.sleep(500)
        assertTrue(store.load().isEmpty())
    }

    // ---- search, paths ----

    @Test fun searchFindsByNameOnTheServerAndFallsBackToThePhoneOffline() {
        children(id("alice", "Notes")).close()      // the phone now knows the folder
        val online = rows(provider.querySearchDocuments(DocId.rootId("p1", "alice"), "shopping", null))
        assertEquals(listOf("shopping.md"), online.map { it[Document.COLUMN_DISPLAY_NAME] })
        net.offline = true
        val c = provider.querySearchDocuments(DocId.rootId("p1", "alice"), "shopping", null)
        assertEquals(1, c.count)
        assertNotNull(c.extras.getString(DocumentsContract.EXTRA_INFO), "says the results come from the phone")
        c.close()
    }

    @Test fun isChildDocumentAndFindDocumentPathWalkTheParents() {
        val file = id("alice", "Taxes", "2026", "declaration.pdf")
        assertTrue(provider.isChildDocument(root("alice"), file))
        assertTrue(provider.isChildDocument(id("alice", "Taxes"), file))
        assertTrue(!provider.isChildDocument(id("alice", "Notes"), file))
        assertTrue(!provider.isChildDocument(root("family"), file))
        val path = provider.findDocumentPath(null, file)
        assertEquals(DocId.rootId("p1", "alice"), path.rootId)
        assertEquals(listOf(root("alice"), id("alice", "Taxes"), id("alice", "Taxes", "2026"), file), path.path)
        assertEquals(listOf(id("alice", "Taxes"), id("alice", "Taxes", "2026"), file), provider.findDocumentPath(id("alice", "Taxes"), file).path)
    }
}
