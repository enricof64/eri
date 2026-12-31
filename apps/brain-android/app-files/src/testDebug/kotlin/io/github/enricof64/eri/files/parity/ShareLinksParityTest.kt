// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files.parity

import androidx.compose.ui.test.isDialog
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onAllNodesWithContentDescription
import androidx.compose.ui.test.onAllNodesWithText
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performScrollTo
import com.github.takahirom.roborazzi.RoborazziOptions
import com.github.takahirom.roborazzi.captureRoboImage
import io.github.enricof64.eri.files.Capabilities
import io.github.enricof64.eri.files.Capability
import io.github.enricof64.eri.files.FakeBackend
import io.github.enricof64.eri.files.FilesBackend
import io.github.enricof64.eri.files.FilesRepository
import io.github.enricof64.eri.files.GatedBackend
import io.github.enricof64.eri.files.MemoryFilesCache
import io.github.enricof64.eri.files.MemoryPinStore
import io.github.enricof64.eri.filesui.FilesEnv
import io.github.enricof64.eri.filesui.FilesRoot
import io.github.enricof64.eri.filesui.NoLocalFiles
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.ThemeMode
import org.junit.Rule
import org.junit.Test
import org.junit.rules.RuleChain
import org.junit.runner.RunWith
import org.robolectric.ParameterizedRobolectricTestRunner
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode

/**
 * ERI Files, public links: the real screens on invented data (the FakeBackend: Alice's space, a link that was not scanned, an expired
 * and a revoked one). Reference shots only: `./gradlew :app-files:recordParityShots -Pparity.out=/abs/dir`.
 */
@RunWith(ParameterizedRobolectricTestRunner::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(sdk = [34], qualifiers = "w402dp-h874dp-xxhdpi")
class ShareLinksParityTest(private val lang: String, private val dark: Boolean) {
    companion object {
        @JvmStatic @ParameterizedRobolectricTestRunner.Parameters(name = "{0}-dark={1}")
        fun params() = Parity.variants
    }

    private val compose = createComposeRule()
    @get:Rule val chain: RuleChain = RuleChain.outerRule(Parity.env(lang, dark)).around(compose)

    private val clock = 1_800_000_000L
    private fun env(): FilesEnv {
        val fake = FakeBackend(capabilities = Capabilities(Capabilities.NATIVE.supported + Capability.EXTERNAL_LINKS), clockSec = { clock })
        val b: FilesBackend = GatedBackend(fake)
        return FilesEnv(b, FilesRepository(b, "alice", MemoryFilesCache(), now = { clock * 1000 }), MemoryPinStore(), NoLocalFiles, { clock * 1000 }, demo = false)
            .also { it.shareBase.value = "https://share.example" }
    }

    private fun waitFor(vararg texts: String) = compose.waitUntil(8_000) { texts.any { compose.onAllNodesWithText(it).fetchSemanticsNodes().isNotEmpty() } }

    private fun shootDialog(state: String) {
        compose.mainClock.advanceTimeBy(1200)
        compose.onNode(isDialog()).captureRoboImage(
            "${Parity.dir()}/files/$state-${if (dark) "dark" else "light"}-$lang${Parity.fsSuffix()}.png",
            roborazziOptions = RoborazziOptions(recordOptions = RoborazziOptions.RecordOptions(resizeScale = 0.5)),
        )
    }

    private fun create(): Pair<String, String> =
        if (lang == "it") "Condividi con link" to "Crea link" else "Share with link" to "Create link"

    @Test fun createFormAndReadyAndList() {
        compose.setContent { BrainTheme(if (dark) ThemeMode.DARK else ThemeMode.LIGHT) { FilesRoot(env()) } }
        val (menu, make) = create()
        waitFor("alice"); compose.onNodeWithText("alice").performClick()
        compose.waitUntil(8_000) { compose.onAllNodesWithContentDescription(if (lang == "it") "Altre azioni" else "More actions").fetchSemanticsNodes().isNotEmpty() }
        compose.onAllNodesWithContentDescription(if (lang == "it") "Altre azioni" else "More actions")[0].performClick()
        compose.onNodeWithText(menu).performClick()
        waitFor(make)
        compose.waitUntil(8_000) { runCatching { compose.onNodeWithText(make).fetchSemanticsNode() }.isSuccess }
        shootDialog("share-create")
        compose.onNodeWithText(make).performScrollTo().performClick()
        waitFor(if (lang == "it") "Link pronto" else "Link ready")
        shootDialog("share-ready")
        compose.onNodeWithText(if (lang == "it") "Chiudi" else "Close").performScrollTo().performClick()
        val links = if (lang == "it") "I miei link pubblici" else "My public links"
        compose.waitUntil(8_000) { compose.onAllNodesWithContentDescription(links).fetchSemanticsNodes().isNotEmpty() }
        compose.onAllNodesWithContentDescription(links)[0].performClick()
        waitFor("Tax papers 2026")
        shootDialog("share-links")
    }
}
