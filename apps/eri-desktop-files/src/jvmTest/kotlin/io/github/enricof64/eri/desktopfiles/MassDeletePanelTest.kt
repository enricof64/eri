// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.desktopfiles

import androidx.compose.runtime.mutableStateOf
import androidx.compose.ui.test.ExperimentalTestApi
import androidx.compose.ui.test.onAllNodesWithText
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.runComposeUiTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

/** The «Syncing stopped» panel drawn headless: what it says, and that no answer is given without the person's tap. */
@OptIn(ExperimentalTestApi::class)
class MassDeletePanelTest {
    private val t = MassTexts.ENGLISH
    private fun set(digest: String, count: Int = 40) = MassDelete(
        digest, count, count, 0, count, 100, 0, "share",
        listOf(HeldPath("Notes/a.txt", "server", false, 1), HeldPath("Photos", "server", true, 39)), more = 3,
    )

    @Test
    fun theSetIsShownAndRestoreAnswersWithTheDigestOfTheSetOnScreen() = runComposeUiTest {
        val answers = mutableListOf<MassAnswer>()
        setContent { MassDeletePanel(set("3f9c0a1b2d4e5f60"), t) { answers += it; MassOutcome.APPLIED } }
        onNodeWithText("Syncing stopped").assertExists()
        onNodeWithText("40 files would be deleted from the server.").assertExists()
        onNodeWithText("Notes/a.txt").assertExists()
        onNodeWithText("Photos  (39 files)").assertExists()
        onNodeWithText("and 3 more").assertExists()
        onNodeWithText("Restore the files").performClick()
        waitUntil(timeoutMillis = 5_000) { answers.isNotEmpty() }
        assertTrue(answers.single() is MassAnswer.Restore)
        assertEquals("3f9c0a1b2d4e5f60", answers.single().digest)
    }

    @Test
    fun confirmAsksASecondTimeNamingTheNumberAndBackAnswersNothing() = runComposeUiTest {
        val answers = mutableListOf<MassAnswer>()
        setContent { MassDeletePanel(set("3f9c0a1b2d4e5f60"), t) { answers += it; MassOutcome.APPLIED } }
        onNodeWithText("Confirm the deletion").performClick()
        onNodeWithText("Delete 40 files?").assertExists()
        onNodeWithText("Go back").performClick()
        waitForIdle()
        assertTrue(answers.isEmpty())
        onNodeWithText("Confirm the deletion").performClick()
        onNodeWithText("Delete 40 files").performClick()
        waitUntil(timeoutMillis = 5_000) { answers.isNotEmpty() }
        assertTrue(answers.single() is MassAnswer.Confirm)
    }

    @Test
    fun aChangedSetDropsTheHalfMadeConfirmationAndSaysSo() = runComposeUiTest {
        val current = mutableStateOf(set("3f9c0a1b2d4e5f60", 40))
        val answers = mutableListOf<MassAnswer>()
        setContent { MassDeletePanel(current.value, t) { answers += it; MassOutcome.APPLIED } }
        onNodeWithText("Confirm the deletion").performClick()
        onNodeWithText("Delete 40 files?").assertExists()
        current.value = set("0000000000000001", 41)
        waitForIdle()
        onNodeWithText("41 files would be deleted from the server.").assertExists()
        onNodeWithText("Delete 41 files?").assertDoesNotExist()
        onNodeWithText("The list changed. Check the new list.").assertExists()
        assertTrue(answers.isEmpty())
    }

    @Test
    fun anOutcomeOfTheEngineIsSaidInWords() = runComposeUiTest {
        setContent { MassDeletePanel(set("3f9c0a1b2d4e5f60"), t) { MassOutcome.CHANGED } }
        onNodeWithText("Restore the files").performClick()
        waitUntil(timeoutMillis = 5_000) { onAllNodesWithTextCount("The list changed. Check the new list.") > 0 }
    }

    private fun androidx.compose.ui.test.ComposeUiTest.onAllNodesWithTextCount(s: String) =
        onAllNodesWithText(s).fetchSemanticsNodes().size
}
