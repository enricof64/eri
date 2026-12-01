// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.assist.device

import android.Manifest
import android.app.NotificationManager
import android.content.Context
import android.content.pm.PackageManager
import androidx.core.app.NotificationManagerCompat
import androidx.core.content.ContextCompat
import io.github.enricof64.eri.shared.device.DevicePermission

/**
 * Which Android permission each phone tool needs, and whether it is granted:
 * the part of the permission logic both apps share (Second Brain's
 * `DevicePermissions` adds its request screen on top; ERI Chat its «ERI in
 * auto» page, SPEC §172).
 */
object DeviceAccess {
    /** Permessi runtime (dialog di sistema). Vuoto = si concede dalle impostazioni. */
    fun runtime(p: DevicePermission): Array<String> = when (p) {
        DevicePermission.CONTACTS -> arrayOf(Manifest.permission.READ_CONTACTS)
        DevicePermission.SMS -> arrayOf(Manifest.permission.SEND_SMS)
        DevicePermission.PHONE -> arrayOf(Manifest.permission.CALL_PHONE)
        DevicePermission.CALENDAR -> arrayOf(Manifest.permission.READ_CALENDAR, Manifest.permission.WRITE_CALENDAR)
        // both: Android 12+ lets the person pick «approssimativa» in the same dialog
        DevicePermission.LOCATION -> arrayOf(Manifest.permission.ACCESS_FINE_LOCATION, Manifest.permission.ACCESS_COARSE_LOCATION)
        DevicePermission.NOTIFICATIONS, DevicePermission.DND -> emptyArray()
    }

    fun granted(context: Context, p: DevicePermission): Boolean = when (p) {
        DevicePermission.NOTIFICATIONS ->
            NotificationManagerCompat.getEnabledListenerPackages(context).contains(context.packageName)
        DevicePermission.DND ->
            context.getSystemService(NotificationManager::class.java)?.isNotificationPolicyAccessGranted == true
        // precise OR approximate is enough (approximate = ~1 km answers)
        DevicePermission.LOCATION -> runtime(p).any { ContextCompat.checkSelfPermission(context, it) == PackageManager.PERMISSION_GRANTED }
        else -> runtime(p).all { ContextCompat.checkSelfPermission(context, it) == PackageManager.PERMISSION_GRANTED }
    }
}
