// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mail.app.shots

import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.onAllNodesWithText
import androidx.compose.ui.test.onRoot
import androidx.compose.ui.test.performClick
import com.github.takahirom.roborazzi.RoborazziOptions
import com.github.takahirom.roborazzi.captureRoboImage
import io.github.enricof64.eri.mailui.AppLockController
import io.github.enricof64.eri.mailui.LockReason
import io.github.enricof64.eri.mailui.LockScreen
import io.github.enricof64.eri.mailui.MailAppEnv
import io.github.enricof64.eri.mailui.MailRoot
import io.github.enricof64.eri.mailui.MailScreen
import io.github.enricof64.eri.mailui.MailSession
import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.shared.net.brainHttpClient
import io.github.enricof64.eri.shared.profile.InMemoryKeyValueStorage
import io.github.enricof64.eri.shared.profile.InMemorySecretStorage
import io.github.enricof64.eri.shared.profile.PersistentProfileStore
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.ThemeMode
import io.ktor.client.engine.mock.MockEngine
import io.ktor.client.engine.mock.respond
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import org.junit.Assume.assumeTrue
import android.app.Application
import android.content.ComponentName
import androidx.activity.ComponentActivity
import androidx.test.core.app.ApplicationProvider
import org.junit.After
import org.junit.Rule
import org.robolectric.shadows.ShadowLooper
import java.util.concurrent.TimeUnit
import kotlinx.coroutines.cancel
import org.junit.rules.ExternalResource
import org.junit.rules.RuleChain
import org.robolectric.Shadows
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.ParameterizedRobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode

/**
 * Reference screenshots of the screens over the demo data (invented mail), in English and Italian, light and dark, at a phone's size.
 * Written only when `MAIL_SHOTS_DIR` is set (`MAIL_SHOTS_DIR=/some/dir [MAIL_SHOTS_FONT_SCALE=2.0] ./gradlew :app-mail:testDebugUnitTest --tests '*MailShotsTest'`);
 * otherwise every test is skipped. Output: `$MAIL_SHOTS_DIR/mail/<state>-<light|dark>-<lang>.png`. Used to compare Android with the iOS simulator.
 */
@RunWith(ParameterizedRobolectricTestRunner::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(sdk = [34], qualifiers = "w402dp-h874dp-xxhdpi")
class MailShotsTest(private val lang: String, private val dark: Boolean) {
    /** Optional system font scale (`MAIL_SHOTS_FONT_SCALE=2.0`): same shots, files get a `-fs2.0` suffix. */
    private val fontScale: Float? = System.getenv("MAIL_SHOTS_FONT_SCALE")?.toFloatOrNull()
    private val fsSuffix: String = fontScale?.let { "-fs$it" } ?: ""

    companion object {
        @JvmStatic @ParameterizedRobolectricTestRunner.Parameters(name = "{0}-{1}")
        fun params() = listOf("en", "it").flatMap { l -> listOf(false, true).map { d -> arrayOf<Any>(l, d) } }
    }

    val rule = createComposeRule()

    /** Runs BEFORE the compose rule starts its activity: skips without MAIL_SHOTS_DIR, sets language and night mode, registers the empty test activity. */
    @get:Rule val chain: RuleChain = RuleChain.outerRule(object : ExternalResource() {
        override fun before() {
            dir()
            val app = ApplicationProvider.getApplicationContext<Application>()
            Shadows.shadowOf(app.packageManager).addActivityIfNotPresent(ComponentName(app.packageName, ComponentActivity::class.java.name))
        }
    }).around(rule)
    private val now = 1_798_000_000_000L
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)
    @After fun stopTheSessionWork() { scope.cancel() }

    // The session works on the main looper (the thread of the composition, no state written from another thread mid-composition); the looper
    // is paused, so the wait moves its clock.
    private fun await(cond: () -> Boolean) = rule.waitUntil(5_000) { ShadowLooper.idleMainLooper(50, TimeUnit.MILLISECONDS); cond() }

    private fun dir(): String {
        val d = System.getenv("MAIL_SHOTS_DIR")
        assumeTrue("MAIL_SHOTS_DIR not set", d != null)
        System.setProperty("roborazzi.test.record", "true")
        java.util.Locale.setDefault(java.util.Locale.forLanguageTag(lang))
        RuntimeEnvironment.setQualifiers("+$lang-${if (dark) "night" else "notnight"}")
        fontScale?.let { RuntimeEnvironment.setFontScale(it) }
        return d!!
    }

    private fun env(lock: AppLockController = AppLockController.off()) = MailAppEnv(
        BrainRepository(PersistentProfileStore(InMemoryKeyValueStorage(), InMemorySecretStorage()), brainHttpClient(MockEngine { respond("{}") })),
        cacheFor = { io.github.enricof64.eri.mail.MemoryMailCache() }, nowMs = { now }, appLock = lock,
    )

    private fun shoot(state: String, screen: MailScreen = MailScreen.INBOX, before: () -> Unit = {}) {
        val out = System.getenv("MAIL_SHOTS_DIR")
        val session = MailSession.demo(scope) { now }
        rule.mainClock.autoAdvance = true
        rule.setContent { androidx.compose.runtime.CompositionLocalProvider(io.github.enricof64.eri.ui.components.LocalOrbAnimationsEnabled provides false) { BrainTheme(if (dark) ThemeMode.DARK else ThemeMode.LIGHT) { MailRoot(env(), session, onLeave = {}, initialScreen = screen) } } }
        await { session.controller.inbox.value.items.isNotEmpty() }
        before()
        rule.waitForIdle()
        rule.onRoot().captureRoboImage("$out/mail/$state-${if (dark) "dark" else "light"}-$lang$fsSuffix.png", roborazziOptions = RoborazziOptions(recordOptions = RoborazziOptions.RecordOptions(resizeScale = 0.5)))
    }

    @Test fun inbox() = shoot("inbox")

    @Test fun conversation() = shoot("conversation") {
        rule.onAllNodesWithText("Bob Rossi, Alice", substring = true)[0].performClick()
        await { rule.onAllNodesWithText("message 3 of 3", substring = true).fetchSemanticsNodes().isNotEmpty() }
    }

    @Test fun settings() = shoot("settings", MailScreen.SETTINGS)

    @Test fun lock() {
        val out = System.getenv("MAIL_SHOTS_DIR")
        rule.setContent { BrainTheme(if (dark) ThemeMode.DARK else ThemeMode.LIGHT) { LockScreen(AppLockController.off(), LockReason.START) } }
        rule.waitForIdle()
        rule.onRoot().captureRoboImage("$out/mail/lock-${if (dark) "dark" else "light"}-$lang$fsSuffix.png", roborazziOptions = RoborazziOptions(recordOptions = RoborazziOptions.RecordOptions(resizeScale = 0.5)))
    }
}
