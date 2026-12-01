// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.assist.voice

import io.github.enricof64.eri.shared.assist.EarconFile
import kotlin.random.Random

/** The moments of the pill that can have a cue (the keys of the pack's `events`, SPEC §41). */
enum class Earcon(val key: String) {
    /** The pill opened. */
    GREET("greet"),
    /** A request was sent and the answer is on its way. */
    ACK("ack"),
    /** An action succeeded, or a silent (text-only) answer is complete. */
    DONE("done"),
    /** The turn or the connection failed. */
    ERROR("error"),
}

/**
 * When the pill plays a cue, from what the voice session reports. Pure logic,
 * no audio: the platform calls [onOpen], [onState] and [onEvent], then plays
 * what [next] returns.
 *
 * Rules:
 * - never while the user is talking (HEARING) or while ERI speaks (SPEAKING):
 *   a cue waits for those to end and expires after a while;
 * - [Earcon.GREET] once per opening, dropped if the user starts talking first;
 *   it waits while the session is still CONNECTING, so it plays once the
 *   microphone is open (in communication mode the phone's echo canceller then
 *   knows the cue and keeps it out of the microphone);
 * - [Earcon.ACK] once per turn, only while nothing of the answer arrived yet,
 *   and only when the answer is going to take a while (SPEC §161): the server
 *   reports work in progress (a `status` line: a tool is running) or nothing
 *   arrived for [ackAfterMs]. A quick answer is its own acknowledgement — a
 *   cue then would only land on top of ERI's first words;
 *   With a server `ack_hint` (SPEC §224.5, [VoiceEvent.AckHint]) the wait of THAT
 *   turn is the hint's `after_ms`, never more than [ackAfterMs], taken once per
 *   turn; without a hint everything is exactly as above;
 * - [Earcon.DONE] after a device action succeeded, or after an answer that was
 *   not spoken (text mode): a spoken answer is its own "done";
 * - [Earcon.ERROR] for a turn ending with an error or the session entering
 *   ERROR, at most once per turn;
 * - a cancelled turn plays nothing.
 */
class EarconPolicy(
    private val clock: () -> Long,
    /** How long a cue may wait for the user/ERI to stop talking. */
    private val maxWaitMs: Long = 4_000,
    /** A greeting later than this would land on top of the conversation. */
    private val greetWaitMs: Long = 2_500,
    /** SPEC §161: thinking this long with no status and no answer earns the ACK. */
    private val ackAfterMs: Long = 1_500,
) {
    private class Pending(val cue: Earcon, val at: Long, val turnId: String?)

    private var pending: Pending? = null
    private var ackedTurn: String? = null
    private var spokenTurn: String? = null
    private var errorTurn: String? = null
    private var lastPhase: VoicePhase? = null
    private var lastError: String? = null
    private var lastActions = 0
    private var thinkingTurn: String? = null
    private var thinkingSince = 0L
    /** SPEC §224.5: the turn a hint was taken for, and its wait (≤ [ackAfterMs]). */
    private var hintTurn: String? = null
    private var hintMs = ackAfterMs

    fun onOpen() {
        pending = Pending(Earcon.GREET, clock(), null)
    }

    fun onState(s: VoiceState) {
        val p = pending
        // the user started talking: a greeting now would talk over them
        if (p?.cue == Earcon.GREET && s.phase == VoicePhase.HEARING) pending = null
        if (s.phase == VoicePhase.SPEAKING && s.turnId != null) spokenTurn = s.turnId
        val tid = s.turnId
        if (s.phase == VoicePhase.THINKING && s.turnActive && tid != null && tid != ackedTurn && s.answer.isBlank()) {
            if (thinkingTurn != tid) {
                thinkingTurn = tid
                thinkingSince = clock()
            }
            if (s.status != null || clock() - thinkingSince >= waitFor(tid)) {
                ackedTurn = tid
                queue(Earcon.ACK, tid)
            }
        }
        if (s.actionsDone > lastActions && s.lastAction?.ok == true) queue(Earcon.DONE, tid)
        lastActions = s.actionsDone
        val newError = s.error != null && s.error != lastError
        if ((s.phase == VoicePhase.ERROR && lastPhase != VoicePhase.ERROR) || newError) error(tid)
        lastError = s.error
        lastPhase = s.phase
    }

    /** How long [turnId] thinks before the cue: the server's hint (once taken) or the default. */
    private fun waitFor(turnId: String): Long = if (turnId == hintTurn) hintMs else ackAfterMs

    /**
     * SPEC §224.5: the hint lowers THIS turn's wait to `after_ms`, once (a second
     * hint of the turn is ignored), never above the default, and only while the
     * turn is still waiting for its first words.
     */
    private fun onAckHint(e: VoiceEvent.AckHint) {
        if (e.turnId == hintTurn || e.turnId == ackedTurn) return
        hintTurn = e.turnId
        hintMs = e.afterMs.coerceIn(0L, ackAfterMs)
    }

    /**
     * Milliseconds until the cue of the turn on screen is due, when a hint lowered
     * it: the platform re-evaluates ([onState] then [next]) after that long, because
     * a quiet THINKING phase produces no state change to do it. Null = no hint, or
     * nothing to wait for (already cued, the answer started, not thinking).
     */
    fun hintDueInMs(s: VoiceState): Long? {
        val tid = s.turnId ?: return null
        if (tid != hintTurn || tid == ackedTurn) return null
        if (s.phase != VoicePhase.THINKING || !s.turnActive || s.answer.isNotBlank()) return null
        val since = if (thinkingTurn == tid) thinkingSince else clock()
        return (hintMs - (clock() - since)).coerceAtLeast(0)
    }

    fun onEvent(e: VoiceEvent) {
        if (e is VoiceEvent.AckHint) { onAckHint(e); return }
        if (e !is VoiceEvent.TurnCompleted) return
        if (e.cancelled) {
            if (pending?.turnId == e.turnId) pending = null
            return
        }
        when {
            e.error != null -> error(e.turnId)
            // an action already queued DONE (state); a spoken answer needs no cue
            e.actions.any { it.ok } -> Unit
            spokenTurn != e.turnId && e.answer.isNotBlank() -> queue(Earcon.DONE, e.turnId)
        }
    }

    /** The cue to play now, if any (and forget it). */
    fun next(s: VoiceState): Earcon? {
        val p = pending ?: return null
        val waited = clock() - p.at
        if (waited > (if (p.cue == Earcon.GREET) greetWaitMs else maxWaitMs)) {
            pending = null
            return null
        }
        if (!canPlay(s)) return null
        // the microphone (and the call audio mode) opens right after connecting
        if (p.cue == Earcon.GREET && s.phase == VoicePhase.CONNECTING) return null
        // the answer started arriving: "one moment" is late
        if (p.cue == Earcon.ACK && (s.answer.isNotBlank() || s.turnId != p.turnId)) {
            pending = null
            return null
        }
        pending = null
        return p.cue
    }

    private fun error(turnId: String?) {
        if (turnId != null && turnId == errorTurn) return
        errorTurn = turnId
        queue(Earcon.ERROR, turnId)
    }

    private fun queue(cue: Earcon, turnId: String?) {
        pending = Pending(cue, clock(), turnId)
    }

    companion object {
        fun canPlay(s: VoiceState): Boolean = s.phase != VoicePhase.HEARING && s.phase != VoicePhase.SPEAKING
    }
}

/**
 * Do Not Disturb and the cues (SPEC brain-assist §41.6). The cues are a
 * courtesy, so under DND they stay silent unless the person turned
 * «Silenzia i segnali in Non disturbare» off (on by default); ERI's spoken
 * answers are not cues and are not affected. Pure: Android passes
 * `NotificationManager.currentInterruptionFilter`.
 */
object EarconDnd {
    /** `INTERRUPTION_FILTER_ALL`: DND is off. */
    const val FILTER_ALL = 1

    /**
     * DND is on: priority only (2), total silence (3) or alarms only (4).
     * Unknown (0) counts as off: better a cue too many than one missing for good.
     */
    fun active(interruptionFilter: Int): Boolean = interruptionFilter in 2..4

    /** May a cue of the pill play now? */
    fun allowed(interruptionFilter: Int, muteInDnd: Boolean): Boolean = !(muteInDnd && active(interruptionFilter))
}

/**
 * Parts of the day a file of the pack can be tagged with (manifest `when`,
 * SPEC §41.1): «Buongiorno» in the morning, «Buonasera» in the evening.
 */
enum class DayPart(val key: String) {
    /** 05:00–13:59 */
    MORNING("morning"),
    /** 14:00–17:59 */
    AFTERNOON("afternoon"),
    /** 18:00–22:59 */
    EVENING("evening"),
    /** 23:00–04:59 */
    NIGHT("night"),
    ;

    companion object {
        /** The part of the day of a local hour (0..23). */
        fun of(hour: Int): DayPart = when (hour) {
            in 5..13 -> MORNING
            in 14..17 -> AFTERNOON
            in 18..22 -> EVENING
            else -> NIGHT
        }
    }
}

/**
 * One file per cue, at random, never the same one twice in a row when there is
 * a choice. With [hour] (local, 0..23) a file tagged with parts of the day
 * (`when`) is a candidate only in those parts; untagged files always are. A
 * tag with no known part counts as untagged; if no file fits the hour the cue
 * stays silent rather than greeting «Buonasera» at breakfast.
 */
class EarconPicker(private val random: Random = Random.Default) {
    private val last = mutableMapOf<Earcon, String>()

    fun pick(cue: Earcon, files: List<EarconFile>, hour: Int? = null): EarconFile? {
        val fit = if (hour == null) files else files.filter { fits(it, DayPart.of(hour)) }
        if (fit.isEmpty()) return null
        val choices = if (fit.size > 1) fit.filter { it.file != last[cue] } else fit
        return choices[random.nextInt(choices.size)].also { last[cue] = it.file }
    }

    companion object {
        fun fits(file: EarconFile, part: DayPart): Boolean {
            val parts = file.dayParts.mapNotNull { k -> DayPart.entries.firstOrNull { it.key == k.trim().lowercase() } }
            return parts.isEmpty() || part in parts
        }
    }
}
