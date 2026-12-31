// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone.domain

/**
 * The optional «Calling…» confirmation of a Recents tap: with the setting on, the call starts after [UNDO_MS] unless the
 * person undoes it. With the setting off (the default) a tap calls immediately, as before.
 */
object CallConfirm {
    const val UNDO_MS = 2_000L

    /** Whether a tap on a Recents row is held for the undo window instead of calling at once. */
    fun deferred(enabled: Boolean): Boolean = enabled

    /** Milliseconds left of the undo window, [UNDO_MS] at the start and never below 0. */
    fun remainingMs(startedAtMs: Long, nowMs: Long): Long = (UNDO_MS - (nowMs - startedAtMs)).coerceIn(0L, UNDO_MS)

    /** The window is over: the call should now be placed (unless it was undone). */
    fun due(startedAtMs: Long, nowMs: Long): Boolean = remainingMs(startedAtMs, nowMs) == 0L
}
