// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onAllNodesWithContentDescription
import androidx.compose.ui.test.onAllNodesWithText
import androidx.compose.ui.test.onNodeWithContentDescription
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performTextInput
import androidx.compose.ui.test.performScrollTo
import io.github.enricof64.eri.files.Capabilities
import io.github.enricof64.eri.files.Capability
import io.github.enricof64.eri.files.FakeBackend
import io.github.enricof64.eri.files.FilesBackend
import io.github.enricof64.eri.files.FilesRepository
import io.github.enricof64.eri.files.GatedBackend
import io.github.enricof64.eri.files.IncomingFile
import io.github.enricof64.eri.files.MemoryFilesCache
import io.github.enricof64.eri.files.MemoryPinStore
import io.github.enricof64.eri.files.MemoryUploadStore
import io.github.enricof64.eri.files.UploadManager
import io.github.enricof64.eri.files.UploadSource
import io.github.enricof64.eri.ui.theme.BrainTheme
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import io.github.enricof64.eri.files.FileOp
import io.github.enricof64.eri.files.OpIds
import kotlinx.coroutines.runBlocking
import kotlin.test.assertEquals
import kotlin.test.assertTrue

/** S3 screens (move, trash, share one folder, send-to) against the FakeBackend: invented data, JVM, Robolectric. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [34])
class FilesS3Test {
    @get:Rule val rule = createComposeRule()
    private val all = Capabilities(Capabilities.NATIVE.supported + Capability.TRASH_PURGE + Capability.SHARE_FOLDER)

    private fun env(caps: Capabilities, uploads: UploadManager? = null, fake: FakeBackend = FakeBackend(capabilities = caps)): Pair<FilesEnv, FakeBackend> {
        val b: FilesBackend = GatedBackend(fake)
        return FilesEnv(b, FilesRepository(b, "alice", MemoryFilesCache(), now = { 1_800_000_000_000L }), MemoryPinStore(), NoLocalFiles, { 1_800_000_000_000L }, demo = true, uploads = uploads) to fake
    }

    private fun openAlice() {
        rule.waitUntil(5_000) { rule.onAllNodesWithText("alice").fetchSemanticsNodes().isNotEmpty() }
        rule.onNodeWithText("alice").performClick()
        rule.waitUntil(5_000) { rule.onAllNodesWithText("Notes").fetchSemanticsNodes().isNotEmpty() }
    }

    private fun waitText(t: String) = rule.waitUntil(5_000) { rule.onAllNodesWithText(t).fetchSemanticsNodes().isNotEmpty() }

    @Test fun aFileIsMovedThroughThePicker() {
        val (e, fake) = env(all)
        rule.setContent { BrainTheme { FilesRoot(e) } }
        openAlice()
        rule.onNodeWithText("Notes").performClick()
        waitText("shopping.md")
        rule.onAllNodesWithContentDescription("More actions")[0].performClick()
        rule.onNodeWithText("Move").performClick()
        waitText("Move here")
        // the picker is locked to this space: it shows the folders of the root, the file itself is not offered
        waitText("Taxes")
        rule.onNodeWithText("Taxes").performClick()
        waitText("2026")
        rule.onNodeWithText("Move here").performClick()
        rule.waitUntil(5_000) { rule.onAllNodesWithText("Move here").fetchSemanticsNodes().isEmpty() }
        val log = fake.callLog
        assertTrue(log.contains("apply"), log.toString())
    }

    private fun trashShopping(fake: FakeBackend) = runBlocking {
        val notes = fake.listFolder("alice").items.first { it.name == "Notes" }
        val f = fake.listFolder("alice", notes.id).items.first { it.name == "shopping.md" }
        fake.apply("alice", listOf(FileOp.Delete(OpIds.newId(), "Notes/shopping.md", expectedItem = f.id)))
        Unit
    }

    @Test fun theTrashScreenListsAndRestores() {
        val (e, fake) = env(all)
        trashShopping(fake)
        rule.setContent { BrainTheme { FilesRoot(e) } }
        openAlice()
        rule.onNodeWithContentDescription("Trash").performClick()
        waitText("shopping.md")
        rule.onNodeWithText("From Notes").assertIsDisplayed()
        rule.onNodeWithText("Restore").performClick()
        waitText("The trash is empty")
        assertEquals(0, runBlocking { fake.trash("alice") }.size)
    }

    @Test fun deleteForGoodAsksFirstAndThenDeletes() {
        val (e, fake) = env(all)
        trashShopping(fake)
        rule.setContent { BrainTheme { FilesRoot(e) } }
        openAlice()
        rule.onNodeWithContentDescription("Trash").performClick()
        waitText("shopping.md")
        // the destructive action is behind the row's menu, away from "Restore"
        rule.onAllNodesWithContentDescription("More actions").let { it[it.fetchSemanticsNodes().size - 1].performClick() }
        rule.onNodeWithText("Delete for good").performClick()
        waitText("Delete shopping.md for good? This cannot be undone.")
        assertEquals(1, runBlocking { fake.trash("alice") }.size)       // nothing yet: the question comes first
        rule.onAllNodesWithText("Delete for good").let { it[it.fetchSemanticsNodes().size - 1].performClick() }
        waitText("The trash is empty")
        assertEquals(0, runBlocking { fake.trash("alice") }.size)
    }

    @Test fun emptyTrashAsksFirst() {
        val (e, fake) = env(all)
        trashShopping(fake)
        rule.setContent { BrainTheme { FilesRoot(e) } }
        openAlice()
        rule.onNodeWithContentDescription("Trash").performClick()
        waitText("Empty trash")
        rule.onNodeWithText("Empty trash").performClick()
        waitText("Delete everything in the trash for good? This cannot be undone.")
        rule.onAllNodesWithText("Empty trash").let { it[it.fetchSemanticsNodes().size - 1].performClick() }
        waitText("The trash is empty")
    }

    @Test fun purgeAndEmptyAreHiddenWhereTheServerHasNoRoute() {
        val (e, _) = env(Capabilities.NATIVE)
        rule.setContent { BrainTheme { FilesRoot(e) } }
        openAlice()
        rule.onNodeWithContentDescription("Trash").performClick()
        waitText("The trash is empty")
        assertTrue(rule.onAllNodesWithText("Empty trash").fetchSemanticsNodes().isEmpty())
        assertTrue(rule.onAllNodesWithText("Delete for good").fetchSemanticsNodes().isEmpty())
    }

    @Test fun shareFolderIsOfferedOnlyWithTheServerCapability() {
        val (without, _) = env(Capabilities.NATIVE)
        rule.setContent { BrainTheme { FilesRoot(without) } }
        openAlice()
        rule.onAllNodesWithContentDescription("More actions")[0].performClick()
        assertTrue(rule.onAllNodesWithText("Share folder").fetchSemanticsNodes().isEmpty())
    }

    @Test fun shareFolderShowsTheSheetWithAGrantAndTheInheritedOnes() {
        val (e, _) = env(all)
        rule.setContent { BrainTheme { FilesRoot(e) } }
        openAlice()
        rule.onAllNodesWithContentDescription("More actions")[0].performClick()
        rule.onNodeWithText("Share folder").performClick()
        waitText("Already has access from above")
        rule.onNodeWithText("Not shared with anyone yet").assertIsDisplayed()
    }

    @Test fun aWriterNeverSeesShareOrPurge() {
        val (e, _) = env(all)
        rule.setContent { BrainTheme { FilesRoot(e) } }
        rule.waitUntil(5_000) { rule.onAllNodesWithText("family").fetchSemanticsNodes().isNotEmpty() }
        rule.onNodeWithText("family").performClick()
        waitText("Holidays")
        rule.onAllNodesWithContentDescription("More actions")[0].performClick()
        assertTrue(rule.onAllNodesWithText("Share folder").fetchSemanticsNodes().isEmpty())
        assertTrue(rule.onAllNodesWithText("Move").fetchSemanticsNodes().isNotEmpty())
    }

    @Test fun theSendToScreenQueuesTheFilesWhereThePersonChoosesAndKicksTheWorker() {
        val fake = FakeBackend(capabilities = all)
        val store = MemoryUploadStore()
        val src = object : UploadSource { override suspend fun read(source: String, offset: Long, max: Int) = ByteArray(0) }
        val mgr = UploadManager(fake, store, src, { 1_800_000_000_000L })
        var kicked = 0
        val b: FilesBackend = GatedBackend(fake)
        val e = FilesEnv(b, FilesRepository(b, "alice", MemoryFilesCache(), now = { 1L }), MemoryPinStore(), NoLocalFiles, { 1L }, demo = false, uploads = mgr, kickUploads = { kicked++ })
        var closed = false
        rule.setContent { BrainTheme { ShareToFilesScreen(e, listOf(IncomingFile("scan.pdf", 10, "file:/p/scan.pdf"), IncomingFile("photo.jpg", 20, "file:/p/photo.jpg"))) { closed = true } } }
        waitText("2 files to send")
        waitText("Alice")                      // two writable spaces: the choice comes first (readable name)
        rule.onNodeWithText("Alice").performClick()
        waitText("Taxes")
        rule.onNodeWithText("Upload here").performClick()
        waitText("You can close this. The upload keeps going in the background.")
        assertEquals(setOf("scan.pdf", "photo.jpg"), store.load().map { it.request.path }.toSet())
        assertEquals(1, kicked)
        // the status screen: the four steps, the files and where they go
        waitText("Received"); waitText("In queue"); waitText("Sending"); waitText("Uploaded")
        waitText("scan.pdf")
        rule.onNodeWithText("Close").performScrollTo().performClick()
        assertTrue(closed)
    }

    private fun sendScreen(store: MemoryUploadStore): Pair<FilesEnv, () -> Unit> {
        val fake = FakeBackend(capabilities = all)
        val src = object : UploadSource { override suspend fun read(source: String, offset: Long, max: Int) = ByteArray(0) }
        val mgr = UploadManager(fake, store, src, { 1_800_000_000_000L })
        val b: FilesBackend = GatedBackend(fake)
        val e = FilesEnv(b, FilesRepository(b, "alice", MemoryFilesCache(), now = { 1L }), MemoryPinStore(), NoLocalFiles, { 1L }, demo = false, uploads = mgr, kickUploads = {})
        return e to {}
    }

    @Test fun searchingFindsAFolderByNameAndChoosingItSendsTheFileThere() {
        val store = MemoryUploadStore()
        val (e, _) = sendScreen(store)
        rule.setContent { BrainTheme { ShareToFilesScreen(e, listOf(IncomingFile("scan.pdf", 10, "file:/p/scan.pdf"))) { } } }
        waitText("Alice")
        rule.onNodeWithText("Search spaces and folders").performTextInput("insurance")
        waitText("Insurance")
        rule.onNodeWithText("Insurance").performClick()
        waitText("Upload here")
        rule.onNodeWithText("Upload here").performClick()
        waitText("You can close this. The upload keeps going in the background.")
        assertEquals(listOf("Insurance/scan.pdf"), store.load().map { it.request.path })
        assertEquals(listOf("family"), store.load().map { it.space })
    }

    @Test fun aNewFolderIsMadeInThePlaceShownAndTheFileGoesIntoIt() {
        val store = MemoryUploadStore()
        val (e, _) = sendScreen(store)
        rule.setContent { BrainTheme { ShareToFilesScreen(e, listOf(IncomingFile("scan.pdf", 10, "file:/p/scan.pdf"))) { } } }
        waitText("Alice"); rule.onNodeWithText("Alice").performClick()
        waitText("Taxes")
        rule.onNodeWithText("New folder").performClick()
        rule.onNodeWithText("Name").performTextInput("Nova trip")
        rule.onNodeWithText("OK").performClick()
        rule.waitUntil(5_000) { rule.onAllNodesWithText("Nova trip").fetchSemanticsNodes().isNotEmpty() }
        rule.onNodeWithText("Upload here").performClick()
        waitText("You can close this. The upload keeps going in the background.")
        assertEquals(listOf("Nova trip/scan.pdf"), store.load().map { it.request.path })
    }
}
