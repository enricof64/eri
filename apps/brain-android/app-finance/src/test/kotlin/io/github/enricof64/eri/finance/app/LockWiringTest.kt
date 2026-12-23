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
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/** The lock cannot be reached around: one entry point, no deep links, the state only in process memory, ON by default. */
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
    fun onlyTheLauncherActivityIsExportedAndItHasNoDeepLinkFilter() {
        val info = app.packageManager.getPackageInfo(app.packageName, PackageManager.GET_ACTIVITIES or PackageManager.GET_SERVICES or PackageManager.GET_RECEIVERS or PackageManager.GET_PROVIDERS)
        val exported = (info.activities.orEmpty().toList() + info.services.orEmpty() + info.receivers.orEmpty() + info.providers.orEmpty()).filter { it.exported && !it.name.startsWith("androidx.") } // tooling / profile installer come from libraries, not from this app
        assertEquals(listOf("io.github.enricof64.eri.finance.app.MainActivity"), exported.map { it.name })
        // the manifest source: the only intent filter is MAIN/LAUNCHER (no VIEW, no data/scheme: no deep link can carry anything into the app)
        val manifest = File("src/main/AndroidManifest.xml").readText()
        assertFalse(manifest.contains("android.intent.action.VIEW"))
        assertFalse(manifest.contains("<data "))
        assertEquals(1, Regex("<intent-filter>").findAll(manifest).count())
    }

    @Test
    fun theUnlockedStateIsNeverPersisted() {
        FinanceContainer(app, TestKeys::cipher)
        // the only things the lock writes are the two settings
        val prefs = app.getSharedPreferences("finance_lock", 0).all.keys
        assertTrue(prefs.all { it == "enabled" || it == "idle_ms" })
    }
}
