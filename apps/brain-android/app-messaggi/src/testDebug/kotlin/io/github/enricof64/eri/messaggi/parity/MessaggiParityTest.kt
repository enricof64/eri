// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.parity

import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.material3.Surface
import androidx.compose.runtime.Composable
import androidx.compose.runtime.Composer
import androidx.compose.runtime.InternalComposeApi
import androidx.compose.runtime.currentComposer
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.test.junit4.createComposeRule
import io.github.enricof64.eri.messaggi.data.MatrixSession
import io.github.enricof64.eri.messaggi.ui.ChatColorPresets
import io.github.enricof64.eri.messaggi.ui.ChatColorsCard
import io.github.enricof64.eri.messaggi.ui.LoginScreen
import io.github.enricof64.eri.messaggi.ui.SettingsScreen
import io.github.enricof64.eri.shared.model.BridgeStatus
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.ThemeMode
import java.io.File
import java.lang.reflect.Method
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.ParameterizedRobolectricTestRunner
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode

/**
 * ERI Messaggi, real Android screens before/after the refactors of SPEC 530+: every `@Preview` of the module
 * (found by name: a no-argument `*Preview(Composer, Int)` function, whatever file it is in) plus a few screens fed
 * with invented data. The previews already carry their own fixtures, so a screen added later is picked up.
 * Output: `$PARITY_SHOTS_DIR/messaggi/<state>-light-<lang>.png`. Only en/it in the light variant: the previews
 * choose their own theme.
 */
@RunWith(ParameterizedRobolectricTestRunner::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(sdk = [34], application = android.app.Application::class, qualifiers = "w402dp-h874dp-xxhdpi")
class MessaggiParityTest(private val lang: String, private val dark: Boolean) {
    companion object {
        @JvmStatic @ParameterizedRobolectricTestRunner.Parameters(name = "{0}-dark={1}")
        fun params() = listOf(arrayOf<Any>("en", false), arrayOf<Any>("it", false))

        private val account = MatrixSession.Account("https://matrix.example.org", "@alice:example.org", "PARITYDEVICE")
    }

    val rule = createComposeRule()
    @get:Rule val chain: org.junit.rules.RuleChain = org.junit.rules.RuleChain.outerRule(Parity.env(lang, dark)).around(rule)

    private fun shoot(state: String, content: @Composable () -> Unit) {
        rule.mainClock.autoAdvance = false
        rule.setContent {
            BrainTheme(if (dark) ThemeMode.DARK else ThemeMode.LIGHT) {
                Surface(Modifier.fillMaxSize(), color = BrainTheme.colors.bg) { content() }
            }
        }
        Parity.shoot(rule, "messaggi", state, lang, dark)
    }

    @Test fun login() = shoot("login") { LoginScreen("https://matrix.example.org", loading = false, error = null, onSignIn = { _, _, _ -> }) }
    @Test fun loginError() = shoot("login-error") { LoginScreen("", loading = true, error = "Invalid credentials", onSignIn = { _, _, _ -> }) }

    @Test fun settingsBridgeDisconnected() = shoot("settings-bridge-disconnected") {
        SettingsScreen(account, {}, {}, eriConnected = true, onConnectEri = {}, onDisconnectEri = {},
            bridgeStatus = BridgeStatus("disconnected", "bad_credentials", canRelink = true), relinkEnabled = true)
    }

    @Test fun settingsBridgeConnected() = shoot("settings-bridge-connected") {
        SettingsScreen(account, {}, {}, eriConnected = false, onConnectEri = {}, onDisconnectEri = {},
            bridgeStatus = BridgeStatus("connected"))
    }

    @Test fun settingsBridgeUnknown() = shoot("settings-bridge-unknown") {
        SettingsScreen(account, {}, {}, eriConnected = true, onConnectEri = {}, onDisconnectEri = {}, bridgeStatus = BridgeStatus("unknown"))
    }

    @Test fun chatColorsPastel() = shoot("chat-colors-pastel") { ChatColorsCard(ChatColorPresets.PASTEL) {} }
    @Test fun chatColorsSalvia() = shoot("chat-colors-salvia") { ChatColorsCard(ChatColorPresets.SALVIA) {} }

    @OptIn(InternalComposeApi::class)
    @Test fun previews() {
        val methods = previewMethods()
        check(methods.isNotEmpty()) { "no @Preview function found" }
        var index by mutableIntStateOf(0)
        rule.mainClock.autoAdvance = false
        rule.setContent { key(index) { Surface(Modifier.fillMaxSize()) { call(methods[index], currentComposer) } } }
        for (i in methods.indices) {
            index = i
            rule.mainClock.advanceTimeByFrame()
            Parity.shoot(rule, "messaggi", "preview-" + methods[i].declaringClass.simpleName.removeSuffix("Kt") + "-" + methods[i].name, lang, dark)
        }
    }

    @Composable private fun call(m: Method, composer: Composer) {
        m.invoke(null, composer, 0)
    }

    /**
     * Finds the previews in the SOURCES (the compiled classes of `main` are not a directory on the test class path):
     * a `fun XxxPreview()` in a file `Foo.kt` of package `p` is the static method `p.FooKt.XxxPreview(Composer, Int)`.
     */
    private fun previewMethods(): List<Method> {
        val src = listOf(File("src/main/kotlin"), File("app-messaggi/src/main/kotlin")).first { it.isDirectory }
        val found = src.walkTopDown().filter { it.extension == "kt" }.sortedBy { it.path }.flatMap { f ->
            val text = f.readText()
            val pkg = Regex("""^package ([\w.]+)""", RegexOption.MULTILINE).find(text)?.groupValues?.get(1) ?: return@flatMap emptySequence()
            Regex("""^(?:private |internal )?fun (\w+Preview)\(\)""", RegexOption.MULTILINE).findAll(text).map { m ->
                "$pkg.${f.nameWithoutExtension}Kt" to m.groupValues[1]
            }
        }.toList()
        check(found.isNotEmpty()) { "no preview function in the sources under $src" }
        return found.map { (cn, name) ->
            Class.forName(cn).getDeclaredMethod(name, Composer::class.java, Int::class.javaPrimitiveType).also { it.isAccessible = true }
        }
    }
}
