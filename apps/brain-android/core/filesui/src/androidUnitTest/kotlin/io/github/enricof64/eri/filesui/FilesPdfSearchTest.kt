// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.hasText
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onAllNodesWithText
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performTextInput
import io.github.enricof64.eri.files.Capabilities
import io.github.enricof64.eri.files.Capability
import io.github.enricof64.eri.files.FakeBackend
import io.github.enricof64.eri.files.FilesError
import io.github.enricof64.eri.files.FilesLoad
import io.github.enricof64.eri.files.FilesRepository
import io.github.enricof64.eri.files.FilesSchema
import io.github.enricof64.eri.files.LocalFileIndex
import io.github.enricof64.eri.files.MemoryFilesCache
import io.github.enricof64.eri.files.MemoryPinStore
import io.github.enricof64.eri.files.PreviewKind
import io.github.enricof64.eri.files.SqlPinStore
import io.github.enricof64.eri.store.openAndroidSqlDb
import io.github.enricof64.eri.ui.theme.BrainTheme
import kotlinx.coroutines.runBlocking
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.annotation.Config
import java.io.File
import kotlin.test.assertEquals
import kotlin.test.assertIs
import kotlin.test.assertTrue

/** The PDF path without the network, and the search screen offline and with the Ask mode, on invented data. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [34])
class FilesPdfSearchTest {
    @get:Rule val rule = createComposeRule()
    private val now = 1_800_000_000_000L

    @Test fun aPdfAlreadyOnThePhoneIsOpenedWithoutAnyCallToTheServer() = runBlocking {
        val ctx = RuntimeEnvironment.getApplication()
        val db = openAndroidSqlDb(ctx, "files-pdf-${System.nanoTime()}.db", FilesSchema)
        try {
            val fake = FakeBackend()
            val space = "alice"
            val item = (fake.listFolder(space).items.first { it.name == "Taxes" }).let { t ->
                val y = fake.listFolder(space, t.id).items.first { it.name == "2026" }
                fake.listFolder(space, y.id).items.first { it.name == "declaration.pdf" }
            }
            val host = AndroidLocalFileHost(ctx, LocalFileIndex(db, "alice", SqlPinStore(db, "alice")), { now })
            val first = host.fetch(fake, space, item) {}
            assertTrue(File(first).isFile)
            assertTrue("readContent" in fake.callLog, "the first open downloads the file")
            fake.callLog.clear()
            // the phone is offline now: every call would fail, and none must be made
            repeat(5) { fake.failures.add(FilesError.Unreachable("offline")) }
            val again = host.fetch(fake, space, item) {}
            assertEquals(first, again)
            assertTrue(fake.callLog.isEmpty(), "no call to the server for a copy that is on the phone: ${fake.callLog}")
        } finally { db.close() }
    }

    @Test fun aPdfThatCannotBeOpenedGoesToTheDetailsCardNotABlankViewer() {
        val ctx = RuntimeEnvironment.getApplication()
        val db = openAndroidSqlDb(ctx, "files-pdf2-${System.nanoTime()}.db", FilesSchema)
        try {
            val host = AndroidLocalFileHost(ctx, LocalFileIndex(db, "alice", SqlPinStore(db, "alice")), { now })
            val missing = File(ctx.cacheDir, "missing.pdf").absolutePath
            assertTrue(!host.canRender(PreviewKind.PDF, missing))
            assertTrue(host.canRender(PreviewKind.IMAGE, missing), "only a PDF is probed")
            assertIs<PdfOpenResult.Failed>(PlatformPdfEngine.open(missing))
        } finally { db.close() }
    }

    private fun env(fake: FakeBackend, cache: MemoryFilesCache = MemoryFilesCache()) =
        FilesEnv(fake, FilesRepository(fake, "alice", cache, now = { now }), MemoryPinStore(), NoLocalFiles, { now }, demo = true)

    @Test fun offlineSearchAnswersFromWhatThePhoneRemembers() {
        val fake = FakeBackend()
        val e = env(fake)
        runBlocking {
            val root = (e.repo.folder("alice", null, "") as FilesLoad.Ready).data
            val taxes = root.entries.first { it.item.name == "Taxes" }
            e.repo.folder("alice", taxes.item.id, taxes.path)
        }
        repeat(20) { fake.failures.add(FilesError.Unreachable("offline")) }
        rule.setContent { BrainTheme { FilesRoot(e) } }
        rule.onNodeWithText("Search").performClick()
        rule.onNodeWithText("Search by file name").performTextInput("2026")
        rule.waitUntil(5_000) { rule.onAllNodesWithText("No connection: showing what this phone remembers").fetchSemanticsNodes().isNotEmpty() }
        rule.onNodeWithText("Taxes/2026").assertIsDisplayed()
    }

    @Test fun offlineWithNothingKnownSaysTheCopyIsEmptyNotThatNothingExists() {
        val fake = FakeBackend()
        repeat(20) { fake.failures.add(FilesError.Unreachable("offline")) }
        rule.setContent { BrainTheme { FilesRoot(env(fake)) } }
        rule.onNodeWithText("Search").performClick()
        rule.onNodeWithText("Search by file name").performTextInput("zzz")
        rule.waitUntil(5_000) { rule.onAllNodesWithText("Nothing found in the copy", substring = true).fetchSemanticsNodes().isNotEmpty() }
    }

    @Test fun askModeIsHiddenOnTheNativeServerAndShownWhenTheBackendHasIt() {
        rule.setContent { BrainTheme { FilesRoot(env(FakeBackend())) } }
        rule.onNodeWithText("Search").performClick()
        rule.waitForIdle()
        assertTrue(rule.onAllNodesWithText("Ask").fetchSemanticsNodes().isEmpty())
    }

    @Test fun askModeAnswersWithItsSources() {
        val fake = FakeBackend(Capabilities(Capabilities.NATIVE.supported + Capability.SEMANTIC_SEARCH))
        rule.setContent { BrainTheme { FilesRoot(env(fake)) } }
        rule.onNodeWithText("Search").performClick()
        rule.onNodeWithText("Ask").performClick()
        rule.onNodeWithText("Ask about your files").performTextInput("declaration")
        rule.onAllNodes(hasText("Ask"))[1].performClick()
        rule.waitUntil(5_000) { rule.onAllNodesWithText("Sources").fetchSemanticsNodes().isNotEmpty() }
    }
}
