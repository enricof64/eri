// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.phone.domain

/** What the missed-call fallback (SPEC 716) posts, decided apart from Android so it is tested. */
object MissedFallbackPolicy {
    /** What to show: [count] calls, and the number/name only when it is one single call. */
    data class Plan(val count: Int, val single: Boolean)

    /** Null = post nothing (Telecom's own notification is already on screen). */
    fun plan(alreadyShowing: Boolean, unreadInLog: Int): Plan? {
        if (alreadyShowing) return null
        val n = maxOf(1, unreadInLog) // the log row may not be written yet: at least the call that just ended
        return Plan(n, single = n == 1)
    }
}
