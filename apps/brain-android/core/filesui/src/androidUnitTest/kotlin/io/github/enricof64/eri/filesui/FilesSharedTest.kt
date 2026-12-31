// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import androidx.compose.ui.test.hasSetTextAction
import androidx.compose.ui.test.performScrollTo
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onAllNodesWithContentDescription
import androidx.compose.ui.test.onAllNodesWithText
import androidx.compose.ui.test.onNodeWithContentDescription
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performTextInput
import io.github.enricof64.eri.files.Capabilities
import io.github.enricof64.eri.files.Capability
import io.github.enricof64.eri.files.ConnectionResult
import io.github.enricof64.eri.files.FakeBackend
import io.github.enricof64.eri.files.FilesAddressStore
import io.github.enricof64.eri.files.FilesBackend
import io.github.enricof64.eri.files.FilesRepository
import io.github.enricof64.eri.files.GatedBackend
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

/** The Shared tab over `GET /v1/files/shared` and the "Files server" screen, against the FakeBackend and a fake address store (invented data). */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [34])
class FilesSharedTest {
    @get:Rule val rule = createComposeRule()

    private class Store(override var filesUrl: String? = null, var answer: ConnectionResult = ConnectionResult.Ok(2)) : FilesAddressStore {
        override val serverUrl = "https://assist.example.test"
        val saved = ArrayList<String?>()
        override suspend fun test(filesUrl: String?) = answer
        override suspend fun save(filesUrl: String?) { saved.add(filesUrl) }
    }

    private fun env(caps: Capabilities, store: FilesAddressStore? = null): FilesEnv {
        val b: FilesBackend = GatedBackend(FakeBackend(capabilities = caps, folderOnlyDemo = true))
        return FilesEnv(b, FilesRepository(b, "alice", MemoryFilesCache(), now = { 1_800_000_000_000L }), MemoryPinStore(), NoLocalFiles, { 1_800_000_000_000L }, demo = true, address = store)
    }

    private val withFolders = Capabilities(Capabilities.NATIVE.supported + Capability.SHARE_FOLDER)

    private fun waitText(t: String) = rule.waitUntil(5_000) { rule.onAllNodesWithText(t).fetchSemanticsNodes().isNotEmpty() }
    private fun gone(t: String) = rule.waitUntil(5_000) { rule.onAllNodesWithText(t).fetchSemanticsNodes().isEmpty() }

    @Test fun sharedFoldersAreListedWithRolesAndOpenedAsARoot() {
        rule.setContent { BrainTheme { FilesRoot(env(withFolders)) } }
        rule.onNodeWithText("Shared").performClick()
        waitText("Shared folders")
        waitText("Trip")
        waitText("Read only · From carla")
        waitText("You can edit · From carla")
        // the space itself is not offered as a space of its own
        assertTrue(rule.onAllNodesWithText("carla-docs").fetchSemanticsNodes().isEmpty())
        rule.onNodeWithText("Trip").performScrollTo().performClick()   // the last row of a small screen
        waitText("plan.md")
        waitText("Photos")
        assertTrue(rule.onAllNodesWithText("Private").fetchSemanticsNodes().isEmpty())
        // read only in the app: no "add" and no row menu
        assertTrue(rule.onAllNodesWithContentDescription("Add").fetchSemanticsNodes().isEmpty())
        // the row menu is for everyone (Info, Share), but a reader is offered no write action in it
        rule.onAllNodesWithContentDescription("More actions")[0].performClick()
        assertTrue(rule.onAllNodesWithText("Info").fetchSemanticsNodes().isNotEmpty())
        assertTrue(rule.onAllNodesWithText("Rename").fetchSemanticsNodes().isEmpty())
        assertTrue(rule.onAllNodesWithText("Move to trash").fetchSemanticsNodes().isEmpty())
    }

    @Test fun aWriteGrantSaysTheAppReadsOnly() {
        rule.setContent { BrainTheme { FilesRoot(env(withFolders)) } }
        rule.onNodeWithText("Shared").performClick()
        waitText("Budget")
        rule.onNodeWithText("Budget").performScrollTo().performClick()   // a small screen: the row sits under the taller tab bar until scrolled to
        waitText("2026.csv")
        waitText("You see only this shared folder. Changes inside it are not available in the app yet.")
        assertTrue(rule.onAllNodesWithContentDescription("Add").fetchSemanticsNodes().isEmpty())
    }

    @Test fun withoutTheRouteNoFolderSectionIsDrawn() {
        rule.setContent { BrainTheme { FilesRoot(env(Capabilities.NATIVE)) } }
        rule.onNodeWithText("Shared").performClick()
        waitText("bob-shared")
        assertTrue(rule.onAllNodesWithText("Shared folders").fetchSemanticsNodes().isEmpty())
    }

    @Test fun theSpaceListHidesASpaceSeenOnlyThroughFolders() {
        rule.setContent { BrainTheme { FilesRoot(env(withFolders)) } }
        waitText("alice")
        assertTrue(rule.onAllNodesWithText("carla-docs").fetchSemanticsNodes().isEmpty())
    }

    /** Avatar -> Settings -> Files server. */
    private fun openServerScreen() {
        rule.onNodeWithContentDescription("Profile and settings").performClick()
        rule.onNodeWithText("Settings").performClick()
        rule.onNodeWithText("Files server").performClick()
    }

    @Test fun theServerScreenTestsBeforeItSavesAndRefusesAWrongHost() {
        val store = Store(answer = ConnectionResult.WrongHost)
        rule.setContent { BrainTheme { FilesRoot(env(withFolders, store)) } }
        waitText("alice")
        openServerScreen()
        waitText("Files server address")
        rule.onAllNodes(hasSetTextAction())[0].performTextInput("my-files.example.test")
        waitText("Address in use: https://my-files.example.test")
        // not tested yet: no way to save
        assertTrue(rule.onAllNodesWithText("Save").fetchSemanticsNodes().isNotEmpty())
        rule.onNodeWithText("Save").performClick()
        assertTrue(store.saved.isEmpty())
        rule.onNodeWithText("Test connection").performClick()
        waitText("Something answers here, but it is not an ERI Files server. Check the address.")
        rule.onNodeWithText("Save").performClick()
        assertTrue(store.saved.isEmpty())
        assertTrue(rule.onAllNodesWithText("Save without a test").fetchSemanticsNodes().isEmpty())
    }

    @Test fun anAcceptedAddressIsSaved() {
        val store = Store()
        rule.setContent { BrainTheme { FilesRoot(env(withFolders, store)) } }
        waitText("alice")
        openServerScreen()
        rule.onAllNodes(hasSetTextAction())[0].performTextInput("my-files.example.test")
        rule.onNodeWithText("Test connection").performClick()
        waitText("Connected: this is an ERI Files server and it accepted your token (2 spaces).")
        rule.onNodeWithText("Save").performClick()
        rule.waitUntil(5_000) { store.saved.isNotEmpty() }
        assertEquals(listOf<String?>("https://my-files.example.test"), store.saved)
    }

    @Test fun plainHttpOutsideALanIsExplainedAndNeverTested() {
        val store = Store()
        rule.setContent { BrainTheme { FilesRoot(env(withFolders, store)) } }
        waitText("alice")
        openServerScreen()
        rule.onAllNodes(hasSetTextAction())[0].performTextInput("http://files.example.test")
        waitText("Plain http:// is allowed only on a home network or VPN. Use https://.")
    }

    @Test fun anOwnAddressCanBeCleared() {
        val store = Store(filesUrl = "https://my-files.example.test")
        rule.setContent { BrainTheme { FilesRoot(env(withFolders, store)) } }
        waitText("alice")
        openServerScreen()
        waitText("Use the address from my account")
        rule.onNodeWithText("Use the address from my account").performClick()
        rule.waitUntil(5_000) { store.saved.isNotEmpty() }
        assertEquals(listOf<String?>(null), store.saved)
    }
}
