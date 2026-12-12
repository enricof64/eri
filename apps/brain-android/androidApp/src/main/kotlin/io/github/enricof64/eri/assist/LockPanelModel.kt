// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.assist

import io.github.enricof64.eri.ui.components.OrbMode

/** What the lock-screen panel is doing right now (SPEC §850.5). Pure, so it is unit-tested. */
enum class LockPhase { IDLE, LISTENING, THINKING, ANSWERED, NEEDS_UNLOCK }

object LockPanelModel {
    /**
     * Listening wins over everything (the mic is open), then a running lookup; then the result:
     * a question that needs the owner is [LockPhase.NEEDS_UNLOCK] even though an unlock prompt is shown as the answer.
     */
    fun phase(listening: Boolean, busy: Boolean, heard: String, answer: String, needsUnlock: Boolean): LockPhase = when {
        listening -> LockPhase.LISTENING
        busy -> LockPhase.THINKING
        heard.isNotBlank() && needsUnlock -> LockPhase.NEEDS_UNLOCK
        answer.isNotEmpty() -> LockPhase.ANSWERED
        else -> LockPhase.IDLE
    }

    fun orbMode(p: LockPhase): OrbMode = when (p) {
        LockPhase.LISTENING -> OrbMode.LISTENING
        LockPhase.THINKING -> OrbMode.THINKING
        LockPhase.ANSWERED -> OrbMode.SPEAKING
        LockPhase.NEEDS_UNLOCK, LockPhase.IDLE -> OrbMode.IDLE
    }

    /** Mic frame (16-bit PCM) to an orb level 0..1. */
    fun level(frame: ShortArray): Float {
        if (frame.isEmpty()) return 0f
        var sum = 0.0
        for (s in frame) sum += s.toDouble() * s
        val rms = kotlin.math.sqrt(sum / frame.size) / 32768.0
        return (rms * 6.0).toFloat().coerceIn(0f, 1f)
    }

    /** Progress 0..1 of the unlock hand-over; with reduced motion only the cross-fade runs (no travel, no scale). */
    fun travel(progress: Float, reduced: Boolean): Float = if (reduced) 0f else progress.coerceIn(0f, 1f)
}

/** The suggestion chips: each one is a question [KeyguardAssist][io.github.enricof64.eri.shared.assist.KeyguardAssist] answers on its own. */
enum class LockChip {
    TIME, DATE, WEATHER, TIMER, ALARM;

    fun query(lang: String): String = when (this) {
        TIME -> if (lang == "it") "che ore sono" else "what time is it" // i18n-ok: the question sent to the classifier, not shown
        DATE -> if (lang == "it") "che giorno è oggi" else "what day is it" // i18n-ok: the question sent to the classifier, not shown
        WEATHER -> if (lang == "it") "che tempo fa" else "what is the weather" // i18n-ok: the question sent to the classifier, not shown
        TIMER -> if (lang == "it") "metti un timer di 5 minuti" else "set a timer for 5 minutes" // i18n-ok: the question sent to the classifier, not shown
        ALARM -> if (lang == "it") "svegliami alle 7" else "wake me up at 7" // i18n-ok: the question sent to the classifier, not shown
    }

    companion object {
        /** Italian for an Italian phone, English otherwise. */
        fun langOf(language: String): String = if (language.lowercase().startsWith("it")) "it" else "en"
    }
}
