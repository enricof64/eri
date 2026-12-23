// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.desktopfiles

import androidx.compose.ui.test.ExperimentalTestApi
import androidx.compose.ui.test.onAllNodesWithText
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.runComposeUiTest
import java.io.File
import java.nio.file.Files
import kotlin.test.Test

/** The shell drawn headless (no window, no screen): the connect page, the demo, the rail. */
@OptIn(ExperimentalTestApi::class)
class UiTest {
    private fun app(): Triple<File, MacContainer, SyncEngine> {
        val d = Files.createTempDirectory("eri-desktop-ui").toFile()
        val dirs = AppDirs(d)
        return Triple(d, MacContainer(dirs), SyncEngine(SyncRegistry(dirs.folders)) { null })
    }

    @Test
    fun firstRunAsksForTheServerAndOffersTheDemo() = runComposeUiTest {
        val (d, c, e) = app()
        setContent { MacApp(c, e, MacTexts.ENGLISH) }
        onNodeWithText("Server address").assertExists()
        onNodeWithText("Token").assertExists()
        onNodeWithText("Connect").assertExists()
        onNodeWithText("Try the demo with invented files").assertExists()
        d.deleteRecursively()
    }

    @Test
    fun theDemoOpensTheSharedFilesScreensAndTheFoldersScreenSaysItHasNothingToSync() = runComposeUiTest {
        val (d, c, e) = app()
        setContent { MacApp(c, e, MacTexts.ENGLISH) }
        onNodeWithText("Try the demo with invented files").performClick()
        waitForIdle()
        // the rail
        // "Files" is also the first tab of the shared screens: several nodes carry it
        assert(onAllNodesWithText("Files").fetchSemanticsNodes().isNotEmpty())
        assert(onAllNodesWithText("Folders").fetchSemanticsNodes().isNotEmpty())
        onNodeWithText("Leave the demo").assertExists()
        onAllNodesWithText("Folders")[0].performClick()
        waitForIdle()
        onNodeWithText("Folders on this Mac").assertExists()
        onNodeWithText("The demo has no folders to sync.").assertExists()
        d.deleteRecursively()
    }
}
