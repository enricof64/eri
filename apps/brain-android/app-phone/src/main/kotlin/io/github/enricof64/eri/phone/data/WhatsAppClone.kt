// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.phone.data

import android.content.ComponentName
import android.content.Context
import android.content.pm.LauncherApps
import android.os.Process
import android.os.UserHandle

/**
 * Samsung Dual Messenger's WhatsApp (SPEC §189.17): a copy installed in another Android user
 * of the same profile group (usually 95). The system chooser does not offer it for wa.me
 * links, and `setPackage` only reaches this user's apps. LauncherApps — the API launchers use
 * to show the clone's icon with its badge — can see it and start its main screen.
 */
object WhatsAppClone {
    data class Clone(val user: UserHandle, val userId: Int, val component: ComponentName)

    fun find(context: Context): Clone? = runCatching {
        val la = context.getSystemService(LauncherApps::class.java) ?: return null
        val me = Process.myUserHandle()
        la.profiles.filter { it != me }.firstNotNullOfOrNull { h ->
            // UserHandle.hashCode() is the user id (getIdentifier() is hidden)
            la.getActivityList("com.whatsapp", h).firstOrNull()?.let { Clone(h, h.hashCode(), it.componentName) }
        }
    }.getOrNull()

    /** Without Shizuku: the clone opens on its chat list (no public way to its chat from here). */
    fun openMain(context: Context, c: Clone): Boolean = runCatching {
        context.getSystemService(LauncherApps::class.java)?.startMainActivity(c.component, c.user, null, null)
        true
    }.getOrDefault(false)
}
