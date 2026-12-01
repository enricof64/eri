// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.phone.data

import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager

/**
 * Obj 4: the "ERI Message" row on the full contact card ([io.github.enricof64.eri.phone.ui.ContactSections],
 * under "App collegate") — an explicit [Intent] straight into ERI Message's own `MainActivity`,
 * same shape as [EriPill]'s own trampoline into ERI Brain (explicit component + an extra, package
 * visibility checked via `resolveActivity` before ever offering the row).
 *
 * [EXTRA_COMPOSE_NUMBER] is a bare string literal, not a shared constant, on purpose: this module
 * does not depend on `app-messaggi` as a Gradle module (same reasoning as [EriPill] never
 * depending on the Second Brain app module for its own extra keys) — it MUST stay equal to
 * `io.github.enricof64.eri.messaggi.domain.LaunchTarget.EXTRA_COMPOSE_NUMBER`.
 */
object EriMessaggiLink {
    private const val ACTIVITY = "io.github.enricof64.eri.messaggi.MainActivity"
    private const val EXTRA_COMPOSE_NUMBER = "compose_number"

    /** `null` when ERI Message is not installed (or [number] is blank) — the caller then does
     * nothing with the row's tap, same "no-op, never a crash" contract as [EriPill.intent]. */
    fun intent(context: Context, messaggiPackage: String, number: String): Intent? {
        if (number.isBlank()) return null
        val i = Intent().setComponent(ComponentName(messaggiPackage, ACTIVITY))
            .putExtra(EXTRA_COMPOSE_NUMBER, number)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        return i.takeIf { runCatching { context.packageManager.resolveActivity(it, PackageManager.MATCH_DEFAULT_ONLY) != null }.getOrDefault(false) }
    }
}
