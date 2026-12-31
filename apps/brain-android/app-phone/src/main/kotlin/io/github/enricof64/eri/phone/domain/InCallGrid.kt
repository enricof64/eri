// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone.domain

/**
 * The control grid of the real in-call screen: three rows of up to three slots.
 * Rows one and two are always full (mute, keypad, route / hold, record, add); the
 * video-invite slot, when the server offers it and the call is not an emergency
 * one, opens a third row on its own, centred.
 */
object InCallGrid {
    const val COLUMNS = 3

    /** Whether the video slot is part of the grid. */
    fun showVideo(offered: Boolean, emergency: Boolean): Boolean = offered && !emergency

    /** Slots per row, top to bottom. */
    fun rows(video: Boolean): List<Int> = if (video) listOf(COLUMNS, COLUMNS, 1) else listOf(COLUMNS, COLUMNS)

    /** The recorder note is shown only when recording is not possible, not already running and not an emergency call. */
    fun showRecorderNote(canRecord: Boolean, recording: Boolean, emergency: Boolean): Boolean = !canRecord && !recording && !emergency
}
