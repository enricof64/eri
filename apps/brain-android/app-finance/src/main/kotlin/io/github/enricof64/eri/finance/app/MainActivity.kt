// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.finance.app

import android.os.Bundle
import android.view.Window
import android.view.WindowManager
import androidx.activity.ComponentActivity
import androidx.activity.compose.BackHandler
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import io.github.enricof64.eri.financeui.AppLock
import io.github.enricof64.eri.financeui.FinanceApp
import io.github.enricof64.eri.financeui.FinanceAppEnv
import io.github.enricof64.eri.ui.theme.BrainAppTheme

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        // Balances never go to a screenshot, a screen recording or the recents thumbnail. Before the first frame, on every screen
        // of this single-activity app (the gate, the demo and the real data alike).
        window.markSecure()
        enableEdgeToEdge()
        val container = (application as FinanceApplication).container
        val env = FinanceAppEnv(
            repository = container.repository,
            cacheFor = container::cacheFor,
            nowMs = { System.currentTimeMillis() },
            // the biometric lock plugs in here (androidx.biometric BiometricPrompt behind AppLock); None until then
            appLock = AppLock.None,
            onSignedOut = container::forget,
            backHandler = { enabled, onBack -> BackHandler(enabled = enabled, onBack = onBack) },
            // `adb shell am start -n <id>/.MainActivity --ez demo true`: screenshots and the App Review build open in the demo
            startInDemo = intent?.getBooleanExtra(EXTRA_DEMO, false) == true,
        )
        setContent {
            BrainAppTheme {
                Surface(color = MaterialTheme.colorScheme.background) { FinanceApp(env) }
            }
        }
    }

    companion object {
        const val EXTRA_DEMO = "demo"
    }
}

/** FLAG_SECURE: no screenshot, no screen recording, a blank recents thumbnail. Called before `setContent`, so no frame is ever unprotected. */
internal fun Window.markSecure() = setFlags(WindowManager.LayoutParams.FLAG_SECURE, WindowManager.LayoutParams.FLAG_SECURE)
