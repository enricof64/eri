// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared.assist.voice

/**
 * Tells that a player is «playing» but nothing comes out: the head position of the track does not move
 * although audio is waiting in it (a Bluetooth route that took the stream and never played it, a focus
 * the system enforces by muting, a dead track). Fed from the writer loop; answers true ONCE per answer.
 */
class PlaybackStallDetector(private val stallMs: Long = 2_500) {
    private var lastHead = -1L
    private var since = 0L
    private var reported = false

    /** A new answer starts: the detector is armed again. */
    fun reset() { lastHead = -1L; since = 0L; reported = false }

    /** [headFrames]: frames the track has played; [bufferedFrames]: written and not yet played; [playing]: play() was called. */
    fun stalled(nowMs: Long, headFrames: Long, bufferedFrames: Long, playing: Boolean): Boolean {
        if (!playing || bufferedFrames <= 0) { lastHead = -1L; return false }
        if (headFrames != lastHead) { lastHead = headFrames; since = nowMs; return false }
        if (reported || nowMs - since < stallMs) return false
        reported = true
        return true
    }
}
