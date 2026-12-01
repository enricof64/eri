// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.assist

/**
 * SPEC §189.30: a pill opened FOR something — today ERI Telefono's long press on its orb
 * (`EXTRA_ASSIST_PROFILE = "phone"`, plus the number on its screen). The trampoline
 * ([AssistLaunchActivity]) leaves the request here, the next pill shown takes it (within
 * [TTL_MS], once) and keeps it while it stays open; the turns then send `profile` and
 * `subject_number` in their `context`, and the server gives that pill the closed phone tool
 * set. Any other opening (side key, widget) finds nothing and is the normal pill.
 * Unknown profiles are dropped here: only names the server knows travel.
 */
object PillRequest {
    const val EXTRA_PROFILE = "io.github.enricof64.eri.extra.ASSIST_PROFILE"
    const val EXTRA_NUMBER = "io.github.enricof64.eri.extra.ASSIST_NUMBER"
    const val TTL_MS = 15_000L
    val KNOWN = setOf("phone")

    data class Active(val profile: String, val number: String?)

    @Volatile private var pending: Pair<Active, Long>? = null

    /** From the trampoline's intent extras; false when nothing valid was asked. */
    fun offer(profile: String?, number: String?, now: Long): Boolean {
        val p = profile?.trim()?.lowercase()?.takeIf { it in KNOWN } ?: return false
        val n = number?.filter { it.isDigit() || it in "+*#" }?.take(32)?.takeIf { it.isNotEmpty() }
        pending = Active(p, n) to now
        return true
    }

    /** The request for the pill being shown now (once; stale requests are dropped). */
    fun take(now: Long): Active? {
        val p = pending ?: return null
        pending = null
        return p.first.takeIf { now - p.second in 0..TTL_MS }
    }
}
