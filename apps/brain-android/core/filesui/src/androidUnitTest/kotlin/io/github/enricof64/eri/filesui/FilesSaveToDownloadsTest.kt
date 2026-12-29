// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import androidx.compose.runtime.Composable
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onAllNodesWithText
import androidx.compose.ui.test.onNodeWithContentDescription
import androidx.compose.ui.test.onLast
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import io.github.enricof64.eri.files.Capabilities
import io.github.enricof64.eri.files.Capability
import io.github.enricof64.eri.files.FakeBackend
import io.github.enricof64.eri.files.FilesBackend
import io.github.enricof64.eri.files.FilesRepository
import io.github.enricof64.eri.files.GatedBackend
import io.github.enricof64.eri.files.MemoryFilesCache
import io.github.enricof64.eri.files.MemoryPinStore
import io.github.enricof64.eri.files.MemoryUploadStore
import io.github.enricof64.eri.files.UploadManager
import io.github.enricof64.eri.files.UploadSource
import io.github.enricof64.eri.ui.theme.BrainTheme
import kotlinx.coroutines.runBlocking
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import kotlin.test.assertEquals
import kotlin.test.assertTrue

/** "Save to Downloads" in the "+" menu: the picked files go into this device's folder of the shared Downloads. Invented data. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [34])
class FilesSaveToDownloadsTest {
    @get:Rule val rule = createComposeRule()

    /** A host whose picker hands back one invented file at once. */
    private val host = object : LocalFileHost by NoLocalFiles {
        @Composable
        override fun rememberFilePicker(onPicked: (List<PickedFile>) -> Unit): (() -> Unit)? = { onPicked(listOf(PickedFile("invoice-nova.pdf", 12, "file:/p/invoice-nova.pdf"))) }
    }

    private fun env(label: String?, fake: FakeBackend, store: MemoryUploadStore): FilesEnv {
        val src = object : UploadSource { override suspend fun read(source: String, offset: Long, max: Int) = ByteArray(0) }
        val b: FilesBackend = GatedBackend(fake)
        return FilesEnv(b, FilesRepository(b, "alice", MemoryFilesCache(), now = { 1L }), MemoryPinStore(), host, { 1L }, demo = false,
            uploads = UploadManager(fake, store, src, { 1_800_000_000_000L }), downloadsLabel = label)
    }

    private fun waitText(t: String) = rule.waitUntil(5_000) { rule.onAllNodesWithText(t).fetchSemanticsNodes().isNotEmpty() }

    @Test fun theFileGoesIntoThisDevicesSubfolderOfDaSistemareDownloads() {
        val fake = FakeBackend(capabilities = Capabilities(Capabilities.NATIVE.supported + Capability.TRASH_PURGE))
        val store = MemoryUploadStore()
        rule.setContent { BrainTheme { FilesRoot(env("iPhone", fake, store)) } }
        waitText("alice")
        rule.onNodeWithContentDescription("Add").performClick()
        rule.onNodeWithText("Save to Downloads").performClick()
        waitText("Which space?")
        // two writable spaces and no last used one: choose the row (readable name), then Continue
        waitText("Alice")
        rule.onNodeWithText("Alice").performClick()
        rule.onNodeWithText("Continue").performClick()
        rule.waitUntil(5_000) { store.load().isNotEmpty() }
        assertEquals(listOf("Da sistemare/Downloads/iPhone/invoice-nova.pdf"), store.load().map { it.request.path })
        // the folders exist on the server now
        val top = runBlocking { fake.listFolder("alice", null).items.firstOrNull { it.name == "Da sistemare" } }
        assertTrue(top != null)
    }

    @Test fun aHostWithoutALabelDoesNotOfferIt() {
        val fake = FakeBackend()
        rule.setContent { BrainTheme { FilesRoot(env(null, fake, MemoryUploadStore())) } }
        waitText("alice")
        rule.onNodeWithContentDescription("Add").performClick()
        waitText("Upload files")
        assertTrue(rule.onAllNodesWithText("Save to Downloads").fetchSemanticsNodes().isEmpty())
    }
}
