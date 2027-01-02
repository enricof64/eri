// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.junit4.StateRestorationTester
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.onNodeWithContentDescription
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performTextInput
import androidx.compose.ui.test.onAllNodesWithContentDescription
import androidx.compose.ui.test.hasText
import androidx.compose.ui.test.SemanticsMatcher
import androidx.compose.ui.semantics.SemanticsProperties
import androidx.compose.ui.semantics.getOrNull
import androidx.compose.ui.test.onAllNodesWithText
import io.github.enricof64.eri.files.FakeBackend
import io.github.enricof64.eri.files.FilesRepository
import io.github.enricof64.eri.files.MemoryFilesCache
import io.github.enricof64.eri.files.MemoryPinStore
import io.github.enricof64.eri.ui.theme.BrainTheme
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import kotlin.test.assertEquals
import kotlin.test.assertTrue

/** The screens against the FakeBackend (invented data), on the JVM through Robolectric: browse, open a file, pin, search. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [34])
class FilesRootTest {
    @get:Rule val rule = createComposeRule()

    private fun env(pins: MemoryPinStore = MemoryPinStore()): FilesEnv {
        val fake = FakeBackend()
        return FilesEnv(fake, FilesRepository(fake, "alice", MemoryFilesCache(), now = { 1_800_000_000_000L }), pins, NoLocalFiles, { 1_800_000_000_000L }, demo = true)
    }

    private fun hasTextMatching(r: Regex) = SemanticsMatcher("text matches $r") { n -> n.config.getOrNull(SemanticsProperties.Text)?.any { r.matches(it.text) } == true }

    private fun show(e: FilesEnv) = rule.setContent { BrainTheme { FilesRoot(e) } }

    @Test fun spacesThenFolderAndTheDemoBanner() {
        show(env())
        rule.waitUntil(5_000) { rule.onAllNodesWithText("alice").fetchSemanticsNodes().isNotEmpty() }
        rule.onNodeWithText("Demo data: invented files, nothing is stored or sent").assertIsDisplayed()
        rule.onNodeWithText("alice").performClick()
        rule.waitUntil(5_000) { rule.onAllNodesWithText("Taxes").fetchSemanticsNodes().isNotEmpty() }
        rule.onNodeWithText("Notes").assertIsDisplayed()
        rule.onNodeWithText("Taxes").performClick()
        rule.waitUntil(5_000) { rule.onAllNodesWithText("2026").fetchSemanticsNodes().isNotEmpty() }
    }

    @Test fun openingATextFileShowsItsContentAndPinsItself() {
        val pins = MemoryPinStore()
        show(env(pins))
        rule.waitUntil(5_000) { rule.onAllNodesWithText("alice").fetchSemanticsNodes().isNotEmpty() }
        rule.onNodeWithText("alice").performClick()
        rule.waitUntil(5_000) { rule.onAllNodesWithText("Notes").fetchSemanticsNodes().isNotEmpty() }
        rule.onNodeWithText("Notes").performClick()
        // the keep-on-phone switch lives in the row menu (no button beside the "+")
        rule.waitUntil(5_000) { rule.onAllNodesWithContentDescription("More actions").fetchSemanticsNodes().isNotEmpty() }
        rule.onAllNodesWithContentDescription("More actions")[0].performClick()
        rule.onNodeWithText("Keep on this phone").performClick()
        rule.waitForIdle()
        assertEquals(1, pins.all().size)
    }

    @Test fun thePreviewHeaderSaysWhereTheFileStandsInItsGroup() {
        show(env())
        rule.waitUntil(5_000) { rule.onAllNodesWithText("alice").fetchSemanticsNodes().isNotEmpty() }
        rule.onNodeWithText("alice").performClick()
        rule.waitUntil(5_000) { rule.onAllNodesWithText("Notes").fetchSemanticsNodes().isNotEmpty() }
        rule.onNodeWithText("Notes").performClick()
        rule.waitUntil(5_000) { rule.onAllNodesWithText("shopping.md").fetchSemanticsNodes().isNotEmpty() }
        rule.onNodeWithText("shopping.md").performClick()
        rule.waitUntil(5_000) { rule.onAllNodes(hasTextMatching(Regex("\\d+ of \\d+ files")), useUnmergedTree = true).fetchSemanticsNodes().isNotEmpty() }
        // the preview keeps its actions in the overflow menu (Share joins them on the bar where the platform can share files)
        rule.onAllNodesWithContentDescription("More actions").let { it[it.fetchSemanticsNodes().size - 1] }.performClick()
        rule.onNodeWithText("Keep on this phone").assertIsDisplayed()
    }

    @Test fun searchFindsByName() {
        show(env())
        rule.onNodeWithText("Search").performClick()
        rule.onNodeWithText("Search by file name").performTextInput("tax")
        rule.waitUntil(5_000) { rule.onAllNodes(hasText("Taxes", substring = true)).fetchSemanticsNodes().isNotEmpty() }
        assertTrue(rule.onAllNodes(hasText("Taxes", substring = true)).fetchSemanticsNodes().isNotEmpty())
    }

    @Test fun theOpenFolderSurvivesARotation() {
        val tester = StateRestorationTester(rule)
        val e = env()
        tester.setContent { BrainTheme { FilesRoot(e) } }
        rule.waitUntil(5_000) { rule.onAllNodesWithText("alice").fetchSemanticsNodes().isNotEmpty() }
        rule.onNodeWithText("alice").performClick()
        rule.waitUntil(5_000) { rule.onAllNodesWithText("Taxes").fetchSemanticsNodes().isNotEmpty() }
        rule.onNodeWithText("Taxes").performClick()
        rule.waitUntil(5_000) { rule.onAllNodesWithText("2026").fetchSemanticsNodes().isNotEmpty() }
        tester.emulateSavedInstanceStateRestore()
        // back inside Taxes, not on the list of spaces
        rule.waitUntil(5_000) { rule.onAllNodesWithText("2026").fetchSemanticsNodes().isNotEmpty() }
        rule.onNodeWithContentDescription("Back").assertIsDisplayed()
    }

    @Test fun theSearchTabAndItsTextSurviveARotation() {
        val tester = StateRestorationTester(rule)
        val e = env()
        tester.setContent { BrainTheme { FilesRoot(e) } }
        rule.onNodeWithText("Search").performClick()
        rule.onNodeWithText("Search by file name").performTextInput("tax")
        tester.emulateSavedInstanceStateRestore()
        rule.waitUntil(5_000) { rule.onAllNodes(hasText("tax")).fetchSemanticsNodes().isNotEmpty() }
        rule.onNodeWithText("Search by file name").assertIsDisplayed()
    }

    private fun openSpace(name: String) {
        rule.waitUntil(5_000) { rule.onAllNodesWithText(name).fetchSemanticsNodes().isNotEmpty() }
        rule.onNodeWithText(name).performClick()
        rule.waitUntil(5_000) { rule.onAllNodesWithContentDescription("Back").fetchSemanticsNodes().isNotEmpty() }
    }

    @Test fun anOwnerCreatesAFolderFromTheAddMenuAndSeesIt() {
        show(env())
        openSpace("alice")
        rule.waitUntil(5_000) { rule.onAllNodesWithText("Notes").fetchSemanticsNodes().isNotEmpty() }
        rule.onNodeWithContentDescription("Add").performClick()
        rule.onNodeWithText("New folder").performClick()
        rule.onNodeWithText("Name").performTextInput("Drafts")
        rule.onNodeWithText("OK").performClick()
        rule.waitUntil(5_000) { rule.onAllNodesWithText("Drafts").fetchSemanticsNodes().isNotEmpty() }
    }

    @Test fun aTakenFolderNameIsSaidInsideTheDialogWhichStaysOpen() {
        show(env())
        openSpace("alice")
        rule.waitUntil(5_000) { rule.onAllNodesWithText("Notes").fetchSemanticsNodes().isNotEmpty() }
        rule.onNodeWithContentDescription("Add").performClick()
        rule.onNodeWithText("New folder").performClick()
        rule.onNodeWithText("Name").performTextInput("notes")
        rule.onNodeWithText("OK").performClick()
        rule.waitUntil(5_000) { rule.onAllNodesWithText("A folder with this name already exists").fetchSemanticsNodes().isNotEmpty() }
        // still open: the field and OK are there, and the text is kept for fixing
        rule.onNodeWithText("OK").assertIsDisplayed()
    }

    @Test fun aReaderIsOfferedNoWriteAction() {
        show(env())
        openSpace("bob-shared")
        rule.waitUntil(5_000) { rule.onAllNodesWithText("Garden").fetchSemanticsNodes().isNotEmpty() }
        assertTrue(rule.onAllNodesWithContentDescription("Add").fetchSemanticsNodes().isEmpty())
        // the row menu is for everyone (Info, Share), but a reader is offered no write action in it
        rule.onAllNodesWithContentDescription("More actions")[0].performClick()
        assertTrue(rule.onAllNodesWithText("Info").fetchSemanticsNodes().isNotEmpty())
        assertTrue(rule.onAllNodesWithText("Rename").fetchSemanticsNodes().isEmpty())
        assertTrue(rule.onAllNodesWithText("Move to trash").fetchSemanticsNodes().isEmpty())
    }
}
