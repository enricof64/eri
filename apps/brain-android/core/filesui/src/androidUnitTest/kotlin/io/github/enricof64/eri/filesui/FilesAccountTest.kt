// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.hasSetTextAction
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onAllNodesWithText
import androidx.compose.ui.test.onNodeWithContentDescription
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performScrollTo
import androidx.compose.ui.test.performTextInput
import androidx.compose.ui.test.performTextReplacement
import io.github.enricof64.eri.files.FakeBackend
import io.github.enricof64.eri.files.FilesRepository
import io.github.enricof64.eri.files.FilesTokenSignIn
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

/** The profile control, the way out of the demo, and the connect form of the "Files server" screen (invented data, JVM, Robolectric). */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [34])
class FilesAccountTest {
    @get:Rule val rule = createComposeRule()

    private class Connector : FilesConnect {
        val connected = mutableListOf<Pair<String, String>>()
        override suspend fun check(address: String, token: String): FilesTokenSignIn.Result =
            if (FilesTokenSignIn.tokenOk(token.trim())) FilesTokenSignIn.Result.Ok("https://files.example.test", 2) else FilesTokenSignIn.Result.BadToken
        override suspend fun connect(url: String, token: String) { connected += url to token }
    }

    private fun env(demo: Boolean, exit: (() -> Unit)? = null, account: FilesAccount? = null, connect: FilesConnect? = null): FilesEnv {
        val fake = FakeBackend()
        return FilesEnv(fake, FilesRepository(fake, "alice", MemoryFilesCache(), now = { 1_800_000_000_000L }), MemoryPinStore(), NoLocalFiles, { 1_800_000_000_000L },
            demo = demo, account = account, onExitDemo = exit, connect = connect)
    }

    private fun waitText(t: String) = rule.waitUntil(5_000) { rule.onAllNodesWithText(t).fetchSemanticsNodes().isNotEmpty() }
    private fun menu() = rule.onNodeWithContentDescription("Profile and settings").performClick()

    @Test fun theDemoBannerAndTheMenuBothLeaveTheDemo() {
        var exits = 0
        rule.setContent { BrainTheme { FilesRoot(env(true, { exits++ })) } }
        waitText("alice")
        rule.onNodeWithText("Exit demo mode").assertIsDisplayed()
        rule.onNodeWithText("Exit demo mode").performClick()
        assertEquals(1, exits)
        menu()
        waitText("Demo data")
        rule.onAllNodesWithText("Exit demo mode")[0].performClick()
        assertEquals(2, exits)
    }

    @Test fun theMenuOffersSettingsAboutAndSignOutAndSignOutAsks() {
        var out = 0
        val account = FilesAccount("Alex", "assist.example.test", "EF", listOf(FilesProfileEntry("p1", "Alex", "assist.example.test", "EF", true)), onSignOut = { out++ }, version = "1.2.3")
        rule.setContent { BrainTheme { FilesRoot(env(false, account = account)) } }
        waitText("alice")
        menu()
        waitText("Alex")
        rule.onNodeWithText("Settings").assertIsDisplayed()
        rule.onNodeWithText("About").performClick()
        waitText("ERI Files 1.2.3")
        rule.onNodeWithText("Close").performClick()
        menu()
        rule.onNodeWithText("Sign out").performClick()
        waitText("Sign out of this profile? The files on the server stay where they are.")
        assertEquals(0, out)
        rule.onAllNodesWithText("Sign out")[0].performClick()
        assertEquals(1, out)
    }

    @Test fun theOtherProfilesCanBeSwitchedTo() {
        var picked: String? = null
        val account = FilesAccount("Alex", "a.example", "EF", listOf(FilesProfileEntry("p1", "Alex", "a.example", "EF", true), FilesProfileEntry("p2", "Carol", "b.example", "CH", false)), onSwitch = { picked = it })
        rule.setContent { BrainTheme { FilesRoot(env(false, account = account)) } }
        waitText("alice")
        menu()
        rule.onNodeWithText("Carol").performClick()
        assertEquals("p2", picked)
    }

    @Test fun theServerScreenInTheDemoHasTheAddressAndTheTokenAndConnects() {
        val c = Connector()
        rule.setContent { BrainTheme { FilesRoot(env(true, {}, connect = c)) } }
        waitText("alice")
        menu()
        rule.onNodeWithText("Settings").performClick()
        rule.onNodeWithText("Files server").performClick()
        // no profile to ask and no address: the form is still there
        waitText("Files server address")
        waitText("ERI Files token (erif_…)")
        val fields = rule.onAllNodes(hasSetTextAction())
        fields[0].performTextInput("files.example.test")
        fields[1].performTextInput("nope")
        rule.onNodeWithText("Test connection").performClick()
        waitText("This is not an ERI Files token. It starts with erif_ and has only letters and digits.")
        assertTrue(c.connected.isEmpty())
        fields[1].performTextReplacement("erif_abcdefghij1234")
        rule.onNodeWithText("Test connection").performClick()
        waitText("Connected: this is an ERI Files server and it accepted your token (2 spaces).")
        rule.onNodeWithText("Connect").performScrollTo().performClick()
        rule.waitUntil(5_000) { c.connected.isNotEmpty() }
        assertEquals("https://files.example.test", c.connected[0].first)
    }

    @Test fun signingOutWithFilesNotUploadedAsksWithTheCountAndGoingBackKeepsEverything() {
        var out = 0; var dismissed = 0
        rule.setContent { BrainTheme { SignOutConfirm(3, { out++ }, { dismissed++ }) } }
        rule.onNodeWithText("3 files are not uploaded yet: if you sign out you lose them. The files on the server stay where they are.").assertIsDisplayed()
        rule.onNodeWithText("Go back").performClick()
        assertEquals(0, out); assertEquals(1, dismissed)
    }

    @Test fun signingOutAnywayIsAnExplicitChoice() {
        var out = 0
        rule.setContent { BrainTheme { SignOutConfirm(2, { out++ }, {}) } }
        assertEquals(0, out, "nothing happens by itself")
        rule.onNodeWithText("Sign out anyway").performClick()
        assertEquals(1, out)
    }

    @Test fun withNothingWaitingTheQuestionIsTheUsualOne() {
        rule.setContent { BrainTheme { SignOutConfirm(0, {}, {}) } }
        rule.onNodeWithText("Sign out of this profile? The files on the server stay where they are.").assertIsDisplayed()
        rule.onNodeWithText("Cancel").assertIsDisplayed()
    }
}
