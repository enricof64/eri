// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.parity

import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onFirst
import androidx.compose.ui.test.performClick
import io.github.enricof64.eri.chat.code.CodeViewModel
import io.github.enricof64.eri.chat.ui.ConversationPane
import io.github.enricof64.eri.chatui.code.BackendCodeSource
import io.github.enricof64.eri.chatui.code.CodeBackend
import io.github.enricof64.eri.chatui.code.FixtureCodeBackend
import io.github.enricof64.eri.shared.history.CodeModelInfo
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.ThemeMode
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.ParameterizedRobolectricTestRunner
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode

/**
 * ERI Code's session composer (SPEC §736), real Android screen on the shared fixture: the chips above the field (mode, model,
 * advisor), and the model picker open on its two screens. Models are fictional.
 */
@RunWith(ParameterizedRobolectricTestRunner::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(sdk = [34], qualifiers = "w402dp-h874dp-xxhdpi")
class CodeParityTest(private val lang: String, private val dark: Boolean) {
    companion object {
        @JvmStatic @ParameterizedRobolectricTestRunner.Parameters(name = "{0}-dark={1}")
        fun params() = Parity.variants
    }

    val rule = createComposeRule()
    @get:Rule val chain: org.junit.rules.RuleChain = org.junit.rules.RuleChain.outerRule(Parity.env(lang, dark)).around(rule)

    private val levels = listOf("off", "low", "medium", "high")
    private var reasoning = "low"
    private val fixture = FixtureCodeBackend()
    private val backend: CodeBackend = object : CodeBackend by fixture {
        override suspend fun session(id: String) = fixture.session(id).copy(status = io.github.enricof64.eri.shared.history.CodeStatus.IDLE,
            modelInfo = io.github.enricof64.eri.shared.history.CodeModelRef("qwen-27b", "qwen-27b", "Qwen 27B", reasoning = reasoning))
        override suspend fun models(): List<CodeModelInfo> = listOf(
            CodeModelInfo("qwen-27b", "Qwen 27B", kind = "local", codeRoles = listOf("executor", "planner"), supportsThinking = true,
                reasoningLevels = listOf("low", "medium", "high"), reasoningOptions = levels, defaultReasoning = "medium", defaultReasoningLevel = "medium",
                startReasoning = "high", description = mapOf("en" to "Everyday driver for code.", "it" to "Il modello di tutti i giorni per il codice.")),
            CodeModelInfo("gemma-31b", "Gemma 31B", kind = "local", codeRoles = listOf("executor")),
            CodeModelInfo("sonnet", "Claude Sonnet", kind = "paid", paid = true, cloud = true, vendor = "anthropic", codeRoles = listOf("executor"),
                supportsThinking = true, reasoningOptions = listOf("off", "low", "high"), startReasoning = "low"),
        )
    }

    private fun shoot(state: String, id: String = "fx-code-new", screen: Boolean = false, after: () -> Unit = {}) {
        val vm = CodeViewModel(BackendCodeSource(backend), { it.message ?: "?" })
        vm.open(id)
        rule.mainClock.autoAdvance = false
        rule.setContent {
            BrainTheme(if (dark) ThemeMode.DARK else ThemeMode.LIGHT) {
                androidx.compose.material3.Surface(Modifier.fillMaxSize(), color = BrainTheme.colors.bg) {
                    val ui by vm.state.collectAsState()
                    val o = ui.open
                    if (o != null) {
                        val extras = io.github.enricof64.eri.chat.ui.codeExtras(o, vm, {}, {})
                        ConversationPane(Fx.model(empty = true, extras = extras), Fx.actions(), Modifier)
                    }
                }
            }
        }
        // let the fixture's session and models load on the main looper
        repeat(20) { rule.mainClock.advanceTimeBy(100); org.robolectric.shadows.ShadowLooper.idleMainLooper() }
        after()
        if (screen) {
            // a sheet is its own window: the whole screen
            rule.mainClock.advanceTimeBy(1200)
            com.github.takahirom.roborazzi.captureScreenRoboImage("${Parity.dir()}/code/$state-${if (dark) "dark" else "light"}-$lang${Parity.fsSuffix()}.png",
                com.github.takahirom.roborazzi.RoborazziOptions(recordOptions = com.github.takahirom.roborazzi.RoborazziOptions.RecordOptions(resizeScale = 0.5)))
        } else Parity.shoot(rule, "code", state, lang, dark)
    }

    /** The level in force is not the recommended one: the amber dot and the level on the chip. */
    @Test fun session() = shoot("session")

    /** The recommended level: the plain chip. */
    @Test fun sessionRecommended() { reasoning = "medium"; shoot("session-recommended") }

    /** The picker opened from the chip (a sheet: its own window, so the shot is the window when the harness finds it). */
    @Test fun picker() = shoot("picker", screen = true) {
        rule.onAllNodes(androidx.compose.ui.test.hasText("Qwen 27B") and androidx.compose.ui.test.hasClickAction()).onFirst().performClick()
        repeat(10) { rule.mainClock.advanceTimeBy(100); org.robolectric.shadows.ShadowLooper.idleMainLooper() }
    }
}
