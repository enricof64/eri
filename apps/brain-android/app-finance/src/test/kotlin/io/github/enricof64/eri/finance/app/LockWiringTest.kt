// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.finance.app

import android.content.pm.PackageManager
import io.github.enricof64.eri.financeui.LockReason
import io.github.enricof64.eri.financeui.LockState
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.annotation.Config
import java.io.File
import kotlin.test.assertEquals
import kotlin.test.assertTrue

/** The lock cannot be reached around: one entry point, one sign-in redirect and no other deep link, the state only in process memory, ON by default. */
@Config(sdk = [34])
@RunWith(RobolectricTestRunner::class)
class LockWiringTest {
    private val app get() = RuntimeEnvironment.getApplication()

    @Test
    fun lockIsOnByDefaultAndAColdProcessStartsLocked() {
        val c = FinanceContainer(app, TestKeys::cipher)
        assertTrue(PrefsLockSettings(app).enabled)
        assertEquals(60_000L, PrefsLockSettings(app).idleTimeoutMs)
        assertEquals(LockState.Locked(LockReason.START), c.lock.state.value)
    }

    @Test
    fun onlyTheLauncherActivityIsExportedAndItHasOnlyTheSignInRedirect() {
        val info = app.packageManager.getPackageInfo(app.packageName, PackageManager.GET_ACTIVITIES or PackageManager.GET_SERVICES or PackageManager.GET_RECEIVERS or PackageManager.GET_PROVIDERS)
        val exported = (info.activities.orEmpty().toList() + info.services.orEmpty() + info.receivers.orEmpty() + info.providers.orEmpty()).filter { it.exported && !it.name.startsWith("androidx.") } // tooling / profile installer come from libraries, not from this app
        // the UnifiedPush library declares two exported components of its own (the distributor must reach them); the app adds none but the launcher
        val library = exported.filter { it.name.startsWith("org.unifiedpush.android.connector.") }.map { it.name }.toSet()
        assertEquals(setOf("org.unifiedpush.android.connector.internal.RaiseToForegroundService", "org.unifiedpush.android.connector.internal.MessagingReceiverImpl"), library)
        assertEquals(listOf("io.github.enricof64.eri.finance.app.MainActivity"), exported.filter { it.name !in library }.map { it.name })
        // the manifest source: MAIN/LAUNCHER plus exactly ONE documented deep link, the sign-in redirect of «Accedi con <provider>»
        // (SPEC §94.6). It lands in the same MainActivity, whose gate shows nothing but the lock screen until it opens, and the activity
        // only hands the URI to OidcRedirects (it reads nothing else from the intent). Any other VIEW/data filter must fail this test.
        val manifest = File("src/main/AndroidManifest.xml").readText()
        // + the UnifiedPush service's own filter (the distributor's PUSH_EVENT, nothing else; the service is not exported: see FinanceNotificationsTest)
        assertEquals(3, Regex("<intent-filter>").findAll(manifest).count())
        assertEquals(1, Regex("android.intent.action.VIEW").findAll(manifest).count())
        val dataTags = Regex("<data [^>]*>").findAll(manifest).map { it.value }.toList()
        assertEquals(1, dataTags.size)
        assertTrue(dataTags.single().contains("android:scheme=\"eri\"") && dataTags.single().contains("android:host=\"oauth\"") && dataTags.single().contains("android:path=\"/callback/finance\""))
    }

    @Test
    fun theUnlockedStateIsNeverPersisted() {
        FinanceContainer(app, TestKeys::cipher)
        // the only things the lock writes are the two settings
        val prefs = app.getSharedPreferences("finance_lock", 0).all.keys
        assertTrue(prefs.all { it == "enabled" || it == "idle_ms" })
    }
}
