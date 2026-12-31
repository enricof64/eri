// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.finance.app

import android.content.Intent
import android.os.Bundle
import android.view.Window
import android.view.WindowManager
import androidx.activity.compose.BackHandler
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.fragment.app.FragmentActivity
import androidx.lifecycle.lifecycleScope
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.launch
import io.github.enricof64.eri.financeui.FinanceApp
import io.github.enricof64.eri.financeui.FinanceAppEnv
import io.github.enricof64.eri.financeui.SwitcherPrivacy
import io.github.enricof64.eri.profileshare.ProfileImportBridge
import io.github.enricof64.eri.ui.oidc.OidcRedirects
import io.github.enricof64.eri.ui.theme.BrainAppTheme

/** A [FragmentActivity] (a [androidx.activity.ComponentActivity]) because `BiometricPrompt` attaches to one. */
class MainActivity : FragmentActivity() {
    private val container get() = (application as FinanceApplication).container

    override fun onStart() {
        super.onStart()
        container.foreground.set(this)
        container.lock.onForeground()
    }

    override fun onStop() {
        container.lock.onBackground()
        super.onStop()
    }

    override fun onDestroy() {
        // the task was swiped away (finishing, not a rotation): the next launch in this same process must ask again
        if (isFinishing && !isChangingConfigurations) container.lock.lockNow()
        if (container.foreground.get() === this) container.foreground.set(null)
        super.onDestroy()
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        // Unless the person allows screenshots (settings, default allowed), balances never go to a screenshot, a screen recording or the recents thumbnail. Before the first frame, on every screen
        // of this single-activity app (the gate, the demo and the real data alike).
        // FragmentActivity on an old fragment (BiometricPrompt): «Use the ERI Brain profile» must use the classic request code
        ProfileImportBridge.useClassicResult()
        // the stored choice first (before any frame), then every change from the settings, at once
        window.setScreenshotsAllowed(container.screenshots.allowed.value)
        // the app-switcher preview: blanked only while the option is on AND amounts are hidden; the screenshot choice stays the other input
        lifecycleScope.launch {
            combine(container.screenshots.allowed, container.switcher.enabled, container.amounts.hidden) { shots, opt, hid -> Triple(shots, opt, hid) }
                .collect { (shots, opt, hid) -> window.applyPrivacy(this@MainActivity, shots, SwitcherPrivacy.shouldBlank(opt, hid)) }
        }
        enableEdgeToEdge()
        if (savedInstanceState == null) handle(intent)
        val env = FinanceAppEnv(
            repository = container.repository,
            cacheFor = container::cacheFor,
            nowMs = { System.currentTimeMillis() },
            // BiometricPrompt with the device credential as the fallback; the gate draws nothing but the lock screen until it opens
            appLock = container.lock,
            onSignedOut = container::forget,
            backHandler = { enabled, onBack -> BackHandler(enabled = enabled, onBack = onBack) },
            // `adb shell am start -n <id>/.MainActivity --ez demo true`: screenshots and the App Review build open in the demo.
            // It only picks WHAT the gate shows after the lock; it never touches the lock (the demo is behind it like everything else).
            startInDemo = intent?.getBooleanExtra(EXTRA_DEMO, false) == true,
            version = BuildConfig.VERSION_NAME,
            sharingPackage = BuildConfig.SECOND_BRAIN_PACKAGE,
            screenshots = container.screenshots,
            amounts = container.amounts,
            switcher = container.switcher,
        )
        setContent {
            BrainAppTheme {
                Surface(color = MaterialTheme.colorScheme.background) { FinanceApp(env) }
            }
        }
    }

    // the classic result of «Use the ERI Brain profile» (see ProfileImportBridge)
    @Suppress("OVERRIDE_DEPRECATION")
    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        if (!ProfileImportBridge.onActivityResult(requestCode, resultCode, data)) super.onActivityResult(requestCode, resultCode, data)
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        handle(intent)
    }

    /** Back from «Accedi con <provider>» (SPEC §94.6): the shared onboarding finishes the sign-in. Nothing else is read from an intent. */
    private fun handle(intent: Intent?) {
        OidcRedirects.offer(intent?.dataString)
    }

    companion object {
        const val EXTRA_DEMO = "demo"
    }
}

/** FLAG_SECURE: no screenshot, no screen recording, a blank recents thumbnail. */
internal fun Window.markSecure() = setFlags(WindowManager.LayoutParams.FLAG_SECURE, WindowManager.LayoutParams.FLAG_SECURE)

/** The user setting «Allow screenshots»: allowed clears FLAG_SECURE, not allowed marks the window secure. Nothing else about the window changes. */
internal fun Window.setScreenshotsAllowed(allowed: Boolean) {
    if (allowed) clearFlags(WindowManager.LayoutParams.FLAG_SECURE) else markSecure()
}

/**
 * True when the window must be FLAG_SECURE: screenshots are not allowed, or (before Android 13, which has a dedicated switch for the
 * recents preview) the app switcher is to be blanked. Pure, so a test pins the table.
 */
internal fun secureFlagWanted(screenshotsAllowed: Boolean, blankSwitcher: Boolean, sdk: Int): Boolean =
    !screenshotsAllowed || (blankSwitcher && sdk < 33)

/**
 * Applies the screenshot choice and the app-switcher option together. Android 13+: the recents preview alone is turned off
 * ([android.app.Activity.setRecentsScreenshotEnabled]), screenshots stay as chosen. Older: FLAG_SECURE while blanking (the only way there).
 */
internal fun Window.applyPrivacy(activity: android.app.Activity, screenshotsAllowed: Boolean, blankSwitcher: Boolean, sdk: Int = android.os.Build.VERSION.SDK_INT) {
    if (secureFlagWanted(screenshotsAllowed, blankSwitcher, sdk)) markSecure() else clearFlags(WindowManager.LayoutParams.FLAG_SECURE)
    // `sdk` is a parameter (tests); the Build check is the one lint recognises
    if (sdk >= 33 && android.os.Build.VERSION.SDK_INT >= android.os.Build.VERSION_CODES.TIRAMISU) activity.setRecentsScreenshotEnabled(!blankSwitcher)
}
