// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.phone.data

import android.app.role.RoleManager
import android.content.Context
import android.content.Intent
import android.provider.Settings

/**
 * P2 opt-in (SPEC §189.9): ERI Telefono as the default phone app. Android gives the
 * role only through its own dialog, and gives it back the same way: an app cannot
 * hand the role to Samsung Phone itself, so «Torna a Samsung» opens the system's
 * «App predefinite» page. Checked at every resume: a revoked role silently brings
 * back P1 (secondary dialer), nothing breaks.
 */
object RoleGate {
    fun available(context: Context): Boolean = runCatching {
        context.getSystemService(RoleManager::class.java).isRoleAvailable(RoleManager.ROLE_DIALER)
    }.getOrDefault(false)

    fun isDefault(context: Context): Boolean = runCatching {
        context.getSystemService(RoleManager::class.java).isRoleHeld(RoleManager.ROLE_DIALER)
    }.getOrDefault(false)

    fun requestIntent(context: Context): Intent? = runCatching {
        context.getSystemService(RoleManager::class.java).createRequestRoleIntent(RoleManager.ROLE_DIALER)
    }.getOrNull()

    /** The system page where the person picks the default phone app again (Samsung Phone). */
    fun manageDefaultsIntent(): Intent = Intent(Settings.ACTION_MANAGE_DEFAULT_APPS_SETTINGS).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
}

/**
 * Android 14+ lets an app show the incoming-call screen over the lock screen only with the
 * full-screen-intent permission; the calling role normally grants it, but the person can
 * revoke it (SPEC §189.20). Before Android 14 it is always granted.
 */
object FullScreen {
    fun allowed(context: Context): Boolean = android.os.Build.VERSION.SDK_INT < 34 ||
        runCatching { context.getSystemService(android.app.NotificationManager::class.java).canUseFullScreenIntent() }.getOrDefault(true)

    @android.annotation.SuppressLint("InlinedApi") // only used from API 34 (allowed() is true below)
    fun settings(context: Context): Intent =
        Intent(Settings.ACTION_MANAGE_APP_USE_FULL_SCREEN_INTENT, android.net.Uri.fromParts("package", context.packageName, null))
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
}
