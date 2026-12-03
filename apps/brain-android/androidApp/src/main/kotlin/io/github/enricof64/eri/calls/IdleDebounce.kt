// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.calls

/** The two PHONE_STATE broadcasts of one hang-up come within a few ms; pure so it is testable without Android classes. */
object IdleDebounce {
    const val WINDOW_MS = 1_500L

    /** Is this IDLE the echo of one already handled? A fresh process (lastIdleAt = 0) never skips. */
    fun isEcho(lastIdleAt: Long, now: Long): Boolean = lastIdleAt != 0L && now - lastIdleAt in 0 until WINDOW_MS
}
