// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.data

import android.media.AudioManager

/** What voice-note playback does with an audio-focus change. */
enum class FocusAction { NONE, PAUSE_FOR_GOOD, PAUSE_TRANSIENT, RESUME }

/**
 * Pure audio-focus policy for a spoken-word stream. Spoken content is PAUSED, never ducked, when
 * another app needs the output briefly (`LOSS_TRANSIENT_CAN_DUCK` too: a voice message played at
 * 20% volume under a navigation prompt is unintelligible, and Android's own guidance for
 * spoken-word apps is to pause). A permanent loss (another media app started) pauses and does NOT
 * resume on its own; a transient loss resumes only if WE paused because of it and the person did not
 * pause meanwhile.
 */
fun focusAction(change: Int, playing: Boolean, pausedByFocus: Boolean): FocusAction = when (change) {
    AudioManager.AUDIOFOCUS_LOSS -> if (playing || pausedByFocus) FocusAction.PAUSE_FOR_GOOD else FocusAction.NONE
    AudioManager.AUDIOFOCUS_LOSS_TRANSIENT, AudioManager.AUDIOFOCUS_LOSS_TRANSIENT_CAN_DUCK ->
        if (playing) FocusAction.PAUSE_TRANSIENT else FocusAction.NONE
    AudioManager.AUDIOFOCUS_GAIN -> if (pausedByFocus && !playing) FocusAction.RESUME else FocusAction.NONE
    else -> FocusAction.NONE
}

/**
 * Whether the screen-off proximity wake lock may be held: only for the earpiece route and only when
 * no external output (headphones, Bluetooth, hearing aid) is connected right now — re-checked at
 * every proximity event because a headset can be connected while a note is already playing.
 */
fun mayHoldProximityScreenOff(route: EarpieceRoute, levelSupported: Boolean, externalRouteActive: Boolean): Boolean =
    !externalRouteActive && shouldHoldScreenOffLock(route, levelSupported)

/** What is left of the deliberate start delay (time to raise the phone) once [elapsedSinceTapMs] — the
 * preparation and route set-up — has already passed: the delay is counted from the TAP, not stacked after it. */
fun remainingStartDelay(budgetMs: Long, elapsedSinceTapMs: Long): Long = (budgetMs - elapsedSinceTapMs).coerceAtLeast(0L)

/**
 * Marks of one tap → first-sound path, in a monotonic clock ([tapAt] = the tap), to log the cost of each
 * stage (`VoiceLatency` tag) and to be asserted in tests. [Stage.FILE] is the time the bubble needed to make
 * the file available (cache hit or download), recorded by the bubble itself, outside the tap path.
 */
class PlaybackTimeline(val tapAt: Long) {
    enum class Stage { PREPARED, STARTED }

    private val marks = mutableMapOf<Stage, Long>()
    fun mark(stage: Stage, at: Long) { marks[stage] = at }
    fun elapsed(stage: Stage): Long? = marks[stage]?.let { it - tapAt }
    fun summary(delayBudgetMs: Long): String =
        "tap->prepared=${elapsed(Stage.PREPARED)}ms tap->started=${elapsed(Stage.STARTED)}ms (start delay budget ${delayBudgetMs}ms)"
}
