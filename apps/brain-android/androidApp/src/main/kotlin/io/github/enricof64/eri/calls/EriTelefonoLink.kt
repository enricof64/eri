// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.calls

import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager

/**
 * [CallsSettingsCard]'s "Apri ERI Telefono" action, once it is the default
 * dialer ([CallHandoff]): an explicit [Intent] straight into ERI Telefono's
 * own `MainActivity`, the same shape as [io.github.enricof64.eri.phone.data.EriPill]'s
 * and [io.github.enricof64.eri.phone.data.EriMessaggiLink]'s own trampolines
 * between the family's apps (explicit component + a package-visibility check
 * via `resolveActivity` before ever offering the button).
 */
object EriTelefonoLink {
    private const val ACTIVITY = "io.github.enricof64.eri.phone.MainActivity"

    /** `null` when ERI Telefono is not installed — the caller then does nothing with the tap. */
    fun intent(context: Context, phonePackage: String): Intent? {
        val i = Intent().setComponent(ComponentName(phonePackage, ACTIVITY)).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        return i.takeIf { runCatching { context.packageManager.resolveActivity(it, PackageManager.MATCH_DEFAULT_ONLY) != null }.getOrDefault(false) }
    }
}
