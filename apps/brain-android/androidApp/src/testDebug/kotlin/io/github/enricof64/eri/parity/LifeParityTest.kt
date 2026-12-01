// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.parity

import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.ui.Modifier
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.lifecycle.viewmodel.compose.viewModel
import io.github.enricof64.eri.brainshell.nav.AppSection
import io.github.enricof64.eri.brainshell.nav.SectionNav
import io.github.enricof64.eri.brainshell.nav.ShellTab
import io.github.enricof64.eri.container
import io.github.enricof64.eri.shared.model.Integration
import io.github.enricof64.eri.shared.model.IntegrationState
import io.github.enricof64.eri.shared.model.Integrations
import io.github.enricof64.eri.shared.profile.Profile
import io.github.enricof64.eri.ui.AssistViewModel
import io.github.enricof64.eri.ui.GallerySamples4
import io.github.enricof64.eri.ui.HomeScreen
import io.github.enricof64.eri.ui.TodayViewModel
import io.github.enricof64.eri.ui.sections.FinanceViewModel
import io.github.enricof64.eri.ui.sections.HealthViewModel
import io.github.enricof64.eri.ui.sections.SystemViewModel
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.ThemeMode
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.ParameterizedRobolectricTestRunner
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode

/**
 * Finanza, Salute and Sistema (SPEC 601), with the sample data of the design gallery. They are long grids, so each state is
 * shot twice: the phone's own height (`finance`) and a tall screen (`finance-tall`) that shows every card, chart and row.
 */
abstract class LifeParityBase(private val lang: String, private val dark: Boolean, private val suffix: String) {
    val rule = createComposeRule()
    @get:Rule val chain: org.junit.rules.RuleChain = org.junit.rules.RuleChain.outerRule(Parity.env(lang, dark)).around(rule)

    @Before fun setUp() { SectionNav.consumeSection() }

    private fun shoot(state: String, section: AppSection) {
        rule.mainClock.autoAdvance = false
        rule.setContent {
            BrainTheme(if (dark) ThemeMode.DARK else ThemeMode.LIGHT) {
                androidx.compose.material3.Surface(Modifier.fillMaxSize(), color = BrainTheme.colors.bg) {
                    val ctx = androidx.compose.ui.platform.LocalContext.current
                    val app = ctx.container
                    val todayVm = viewModel { TodayViewModel(app) }
                    val assistVm = viewModel { AssistViewModel(app, ctx.applicationContext) }
                    val fin = viewModel { FinanceViewModel(app) }
                    val health = viewModel { HealthViewModel(app) }
                    val sys = viewModel { SystemViewModel(app) }
                    SectionNav.open(SectionNav.Request(section))
                    LaunchedEffect(Unit) {
                        repeat(14) {
                            fin.preview(GallerySamples4.finance())
                            health.preview(GallerySamples4.health())
                            sys.preview(GallerySamples4.system(), integrations())
                            kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.IO) { kotlinx.coroutines.delay(250) }
                        }
                    }
                    HomeScreen(Profile("sample", "Dev"), todayVm, assistVm, onProfileClick = {}, initialTab = ShellTab.ALTRO)
                }
            }
        }
        Thread.sleep(3200)
        Parity.shoot(rule, "brain", state + suffix, lang, dark)
    }

    private fun integrations() = Integrations(
        version = 1, webBase = "https://brain.example.org",
        items = listOf(
            Integration("i1", "Calendario", "personal", IntegrationState.CONNECTED, "", "Sincronizzato", "settings.links", "/settings/links", "", true, null, null),
            Integration("i2", "GitHub", "personal", IntegrationState.NEEDS_ACTION, "", "Token scaduto", "settings.links", "/settings/links", "", false, null, "Rinnova il token."),
            Integration("i3", "Immich", "server", IntegrationState.PROVIDED_BY_SERVER, "", "Foto del server", "server.env", null, "", true, null, null),
            Integration("i4", "Home Assistant", "tool_server", IntegrationState.OFF, "", "", "settings.tools", "/studio/tools", "", false, null, null),
        ),
        errors = listOf("meteo"),
    )

    @Test fun finance() = shoot("finance", AppSection.FINANZA)
    @Test fun health() = shoot("health", AppSection.SALUTE)
    @Test fun system() = shoot("system", AppSection.SISTEMA)
}

@RunWith(ParameterizedRobolectricTestRunner::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(sdk = [34], application = ParityBrainApplication::class, qualifiers = "w402dp-h874dp-xxhdpi")
class LifeParityTest(lang: String, dark: Boolean) : LifeParityBase(lang, dark, "") {
    companion object {
        @JvmStatic @ParameterizedRobolectricTestRunner.Parameters(name = "{0}-dark={1}")
        fun params() = Parity.variants
    }
}

@RunWith(ParameterizedRobolectricTestRunner::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(sdk = [34], application = ParityBrainApplication::class, qualifiers = "w402dp-h2600dp-xxhdpi")
class LifeTallParityTest(lang: String, dark: Boolean) : LifeParityBase(lang, dark, "-tall") {
    companion object {
        @JvmStatic @ParameterizedRobolectricTestRunner.Parameters(name = "{0}-dark={1}")
        fun params() = Parity.variants
    }
}
