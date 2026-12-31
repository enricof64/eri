// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone.parity

import androidx.compose.ui.test.junit4.ComposeContentTestRule
import androidx.compose.ui.test.onRoot
import com.github.takahirom.roborazzi.RoborazziOptions
import com.github.takahirom.roborazzi.captureRoboImage
import org.junit.Assume.assumeTrue
import org.junit.rules.ExternalResource
import org.robolectric.RuntimeEnvironment

/**
 * Shared by the parity tests of the four apps (copy per module, on purpose: a test-only helper is not worth a module).
 * One test class instance = one (language, theme) variant; every test method = one screen state.
 * Output: `$PARITY_SHOTS_DIR/<app>/<state>-<theme>-<lang>.png`, 402x874 dp at 3x like the iOS simulator.
 */
object Parity {
    val variants: List<Array<Any>> =
        listOf("en", "it").flatMap { lang -> listOf(false, true).map { dark -> arrayOf<Any>(lang, dark) } }

    fun dir(): String {
        val d = System.getenv("PARITY_SHOTS_DIR")
        assumeTrue("PARITY_SHOTS_DIR not set (use ./gradlew recordParityShots)", d != null)
        System.setProperty("roborazzi.test.record", "true")
        return d!!
    }

    /**
     * Runs BEFORE the compose rule launches its activity (RuleChain.outerRule): checks the environment, sets language and night mode, and
     * registers `androidx.activity.ComponentActivity` with the package manager. `ui-test-manifest` would do the last one, but as a debug
     * dependency it ships an exported activity in the published debug APKs; here it stays out of them.
     */
    fun env(lang: String, dark: Boolean) = object : ExternalResource() {
        override fun before() {
            dir()
            prepare(lang, dark)
            val app = androidx.test.core.app.ApplicationProvider.getApplicationContext<android.app.Application>()
            org.robolectric.Shadows.shadowOf(app.packageManager).addActivityIfNotPresent(
                android.content.ComponentName(app.packageName, androidx.activity.ComponentActivity::class.java.name),
            )
        }
    }

    fun prepare(lang: String, dark: Boolean) {
        java.util.Locale.setDefault(java.util.Locale.forLanguageTag(lang))
        RuntimeEnvironment.setQualifiers("+$lang-${if (dark) "night" else "notnight"}")
        fontScale()?.let { RuntimeEnvironment.setFontScale(it) }
    }

    /** Optional system font scale for the whole run (`-Pparity.fontScale=2.0`, see gradle/parity.gradle.kts); null = default 1.0. */
    fun fontScale(): Float? = System.getenv("PARITY_FONT_SCALE")?.toFloatOrNull()

    /** File-name suffix of a scaled run (`-fs2.0`), so the PNGs of a large-font run never overwrite the default ones. */
    fun fsSuffix(): String = fontScale()?.let { "-fs$it" } ?: ""

    /** Freezes the clock (infinite animations never go idle), lets the layout settle, writes the PNG. */
    fun shoot(rule: ComposeContentTestRule, app: String, state: String, lang: String, dark: Boolean, scale: Double = 0.5) {
        rule.mainClock.advanceTimeBy(1200)
        rule.onRoot().captureRoboImage(
            "${dir()}/$app/$state-${if (dark) "dark" else "light"}-$lang${fsSuffix()}.png",
            roborazziOptions = RoborazziOptions(recordOptions = RoborazziOptions.RecordOptions(resizeScale = scale)),
        )
    }

    /** Like [shoot] but captures the whole screen, windows included (AlertDialog, ModalBottomSheet live in their own window). */
    fun shootScreen(rule: ComposeContentTestRule, app: String, state: String, lang: String, dark: Boolean, scale: Double = 0.5) {
        rule.mainClock.advanceTimeBy(1200)
        com.github.takahirom.roborazzi.captureScreenRoboImage(
            "${dir()}/$app/$state-${if (dark) "dark" else "light"}-$lang${fsSuffix()}.png",
            roborazziOptions = RoborazziOptions(recordOptions = RoborazziOptions.RecordOptions(resizeScale = scale)),
        )
    }
}
