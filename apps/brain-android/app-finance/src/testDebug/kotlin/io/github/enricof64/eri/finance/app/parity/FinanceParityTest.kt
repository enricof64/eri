// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.finance.app.parity

import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onAllNodesWithContentDescription
import androidx.compose.ui.test.onAllNodesWithText
import androidx.compose.ui.test.onLast
import androidx.compose.ui.test.performClick
import io.github.enricof64.eri.finance.MemoryFinanceCache
import io.github.enricof64.eri.financeui.FinanceApp
import io.github.enricof64.eri.financeui.FinanceAppEnv
import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.shared.net.brainHttpClient
import io.github.enricof64.eri.shared.profile.InMemoryKeyValueStorage
import io.github.enricof64.eri.shared.profile.InMemorySecretStorage
import io.github.enricof64.eri.shared.profile.PersistentProfileStore
import io.github.enricof64.eri.ui.theme.BrainAppTheme
import io.ktor.client.engine.mock.MockEngine
import io.ktor.client.engine.mock.respondOk
import org.junit.Rule
import org.junit.Test
import org.junit.rules.RuleChain
import org.junit.runner.RunWith
import org.robolectric.ParameterizedRobolectricTestRunner
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode

/**
 * ERI Finance: the main screens of the demo (invented accounts, nothing leaves the JVM), for the large-font check.
 * Reference shots only: `./gradlew :app-finance:recordParityShots -Pparity.out=/abs/dir -Pparity.fontScale=2.0`.
 */
@RunWith(ParameterizedRobolectricTestRunner::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(sdk = [34], qualifiers = "w402dp-h874dp-xxhdpi")
class FinanceParityTest(private val lang: String, private val dark: Boolean) {
    companion object {
        @JvmStatic @ParameterizedRobolectricTestRunner.Parameters(name = "{0}-dark={1}")
        fun params() = Parity.variants.filter { !(it[1] as Boolean) }
    }

    private val compose = createComposeRule()
    @get:Rule val chain: RuleChain = RuleChain.outerRule(Parity.env(lang, dark)).around(compose)

    private fun env() = FinanceAppEnv(
        repository = BrainRepository(PersistentProfileStore(InMemoryKeyValueStorage(), InMemorySecretStorage()), brainHttpClient(MockEngine { respondOk() })),
        cacheFor = { MemoryFinanceCache() },
        nowMs = { 1_800_000_000_000L },
        startInDemo = true,
    )

    private val it = lang == "it"
    private fun waitFor(text: String) = compose.waitUntil(15_000) { compose.onAllNodesWithText(text).fetchSemanticsNodes().isNotEmpty() }
    private fun tab(label: String) { compose.onAllNodesWithText(label).onLast().performClick(); compose.waitForIdle() }
    private fun settle() { Thread.sleep(600); compose.waitForIdle() }

    @Test fun mainScreens() {
        compose.setContent { BrainAppTheme { Surface(color = MaterialTheme.colorScheme.background) { FinanceApp(env()) } } }
        waitFor(if (it) "Patrimonio netto" else "Net worth")
        settle()
        Parity.shoot(compose, "finance", "overview", lang, dark)
        // the eye: the same screen with amounts hidden (charts must show no figure and no trend)
        compose.onAllNodesWithContentDescription(if (it) "Nascondi gli importi" else "Hide amounts")[0].performClick()
        settle()
        Parity.shoot(compose, "finance", "overview-hidden", lang, dark)
        compose.onAllNodesWithContentDescription(if (it) "Mostra gli importi" else "Show amounts")[0].performClick()
        tab("Budget"); settle()
        Parity.shoot(compose, "finance", "budget", lang, dark)
        tab(if (it) "Piano" else "Plan"); settle()
        Parity.shoot(compose, "finance", "plan", lang, dark)
        tab(if (it) "Investimenti" else "Investments"); settle()
        Parity.shoot(compose, "finance", "investments", lang, dark)
        tab(if (it) "Beni" else "Assets"); settle()
        Parity.shoot(compose, "finance", "assets", lang, dark)
    }
}
