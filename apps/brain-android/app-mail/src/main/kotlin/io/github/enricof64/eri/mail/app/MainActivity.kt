// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mail.app

import android.Manifest
import android.content.Intent
import android.content.pm.PackageManager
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
import kotlinx.coroutines.launch
import io.github.enricof64.eri.mail.app.sync.MailSyncScheduler
import io.github.enricof64.eri.mailui.MailApp
import io.github.enricof64.eri.mailui.MailAppEnv
import io.github.enricof64.eri.profileshare.ProfileImportBridge
import io.github.enricof64.eri.ui.oidc.OidcRedirects
import io.github.enricof64.eri.ui.theme.BrainAppTheme
import java.util.TimeZone

/** A [FragmentActivity] (a [androidx.activity.ComponentActivity]) because `BiometricPrompt` attaches to one. */
class MainActivity : FragmentActivity() {
    private val container get() = (application as MailApplication).container

    /** Android 13+: the notification permission, asked only when the person switches the new-mail alert on. */
    fun askNotificationPermission() {
        // the classic request: this activity is a FragmentActivity pinned to an old fragment by BiometricPrompt, where the ActivityResult
        // API is not safe (lint InvalidFragmentVersionForActivityResult)
        requestPermissions(arrayOf(Manifest.permission.POST_NOTIFICATIONS), REQ_NOTIFICATIONS)
    }

    private val phoneContacts by lazy { AndroidPhoneContacts(this) }
    private val filePicker by lazy { AndroidFilePicker(this) }

    override fun onRequestPermissionsResult(requestCode: Int, permissions: Array<out String>, grantResults: IntArray) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults)
        if (requestCode == REQ_CONTACTS) phoneContacts.onPermissionResult(grantResults.firstOrNull() == PackageManager.PERMISSION_GRANTED)
        if (requestCode == REQ_NOTIFICATIONS) container.alerts.onPermissionResult(grantResults.firstOrNull() == PackageManager.PERMISSION_GRANTED)
    }

    override fun onStart() {
        super.onStart()
        // «opened lately» is what keeps the periodic check alive (7 days); opening the app also queues it again if it had stopped
        container.alertPrefs.lastOpenedMs = System.currentTimeMillis()
        if (container.alertPrefs.syncOn) MailSyncScheduler.ensure(applicationContext)
        container.foreground.set(this)
        container.lock.onForeground()
        container.watchNetwork()
        container.kick()
    }

    override fun onStop() {
        container.unwatchNetwork()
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
        // Unless the person allows screenshots (settings, default allowed), mail never goes to a screenshot, a screen recording or the recents thumbnail. Before the first frame, on every screen
        // of this single-activity app (the gate, the demo and the real mail alike).
        // FragmentActivity on an old fragment (BiometricPrompt): «Use the ERI Brain profile» must use the classic request code
        ProfileImportBridge.useClassicResult()
        // the stored choice first (before any frame), then every change from the settings, at once
        window.setScreenshotsAllowed(container.screenshots.allowed.value)
        lifecycleScope.launch { container.screenshots.allowed.collect { window.setScreenshotsAllowed(it) } }
        enableEdgeToEdge()
        if (savedInstanceState == null) handle(intent)
        val env = MailAppEnv(
            repository = container.repository,
            cacheFor = container::cacheFor,
            nowMs = { System.currentTimeMillis() },
            utcOffsetMinutes = { TimeZone.getDefault().getOffset(System.currentTimeMillis()) / 60_000 },
            // BiometricPrompt with the device credential as the fallback; the gate draws nothing but the lock screen until it opens
            appLock = container.lock,
            onSignedOut = container::forget,
            backHandler = { enabled, onBack -> BackHandler(enabled = enabled, onBack = onBack) },
            refreshSignal = container.refreshSignal,
            // `adb shell am start -n <id>/.MainActivity --ez demo true`: screenshots and the store review open in the demo.
            // It only picks WHAT the gate shows after the lock; it never touches the lock (the demo is behind it like everything else).
            startInDemo = intent?.getBooleanExtra(EXTRA_DEMO, false) == true,
            alerts = container.alerts,
            beforeSignOut = container::beforeSignOut,
            sharingPackage = BuildConfig.SECOND_BRAIN_PACKAGE,
            screenshots = container.screenshots,
            htmlView = { html, m -> MailHtmlView(html, m) },
            files = AndroidMailFiles(applicationContext),
            phoneContacts = phoneContacts,
            filePicker = filePicker,
            phoneLanguage = { java.util.Locale.getDefault().language },
        )
        setContent {
            BrainAppTheme {
                Surface(color = MaterialTheme.colorScheme.background) { MailApp(env) }
            }
        }
    }

    // the classic result of «Use the ERI Brain profile» (see ProfileImportBridge)
    @Suppress("OVERRIDE_DEPRECATION")
    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        if (filePicker.onResult(requestCode, resultCode, data)) return
        if (!ProfileImportBridge.onActivityResult(requestCode, resultCode, data)) super.onActivityResult(requestCode, resultCode, data)
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        handle(intent)
    }

    /** Back from «Accedi con <provider>» (SPEC §94.6): the shared onboarding finishes the sign-in. Nothing else is read from an intent. */
    private fun handle(intent: Intent?) {
        if (!OidcRedirects.offer(intent?.dataString)) io.github.enricof64.eri.mailui.MailLinkInbox.offer(intent?.dataString)
    }

    companion object {
        const val EXTRA_DEMO = "demo"
        private const val REQ_NOTIFICATIONS = 41
        internal const val REQ_CONTACTS = 42
        internal const val REQ_PICK_FILE = 43
    }
}

/** FLAG_SECURE: no screenshot, no screen recording, a blank recents thumbnail. */
internal fun Window.markSecure() = setFlags(WindowManager.LayoutParams.FLAG_SECURE, WindowManager.LayoutParams.FLAG_SECURE)

/** The user setting «Allow screenshots»: allowed clears FLAG_SECURE, not allowed marks the window secure. Nothing else about the window changes. */
internal fun Window.setScreenshotsAllowed(allowed: Boolean) {
    if (allowed) clearFlags(WindowManager.LayoutParams.FLAG_SECURE) else markSecure()
}
