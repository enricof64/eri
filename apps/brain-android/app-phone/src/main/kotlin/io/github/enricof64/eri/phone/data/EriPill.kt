// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.phone.data

import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager

/**
 * Long press on the orb (SPEC §189.2): ERI's voice pill, the one of ERI Brain (side key,
 * push-to-talk), through ERI Brain's trampoline `assist.AssistLaunchActivity` — the same
 * door ERI Chat's widget and ERI Task's voice quick-add use (family signature permission).
 * `EXTRA_PROFILE = "phone"` names the calls/contacts tool profile (§189.13); ERI Brain
 * versions that do not know it simply open the normal pill. Null = ERI Brain missing.
 */
object EriPill {
    private const val ACTION_START_ASSIST = "io.github.enricof64.eri.action.START_ASSIST"
    private const val TRAMPOLINE = "io.github.enricof64.eri.assist.AssistLaunchActivity"
    const val EXTRA_PROFILE = "io.github.enricof64.eri.extra.ASSIST_PROFILE"
    /** The number on screen (a contact sheet, the call), as context for the request. */
    const val EXTRA_NUMBER = "io.github.enricof64.eri.extra.ASSIST_NUMBER"

    fun intent(context: Context, secondBrainPackage: String, number: String? = null): Intent? {
        val i = Intent(ACTION_START_ASSIST).setComponent(ComponentName(secondBrainPackage, TRAMPOLINE))
            .putExtra(EXTRA_PROFILE, "phone")
            .apply { number?.takeIf { it.isNotBlank() }?.let { putExtra(EXTRA_NUMBER, it) } }
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        return i.takeIf { runCatching { context.packageManager.resolveActivity(it, PackageManager.MATCH_DEFAULT_ONLY) != null }.getOrDefault(false) }
    }
}
