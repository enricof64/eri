// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.history

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlin.math.ceil
import kotlin.math.max

/**
 * An in-chat timer (SPEC §33): a card with a countdown in the assistant's
 * message. The end time is the SERVER's ([endsAt], UTC epoch seconds).
 *
 * One alarm only: [phone] = true means the phone's Clock app holds the timer
 * and rings; the card is only a view and the app never alerts on its own.
 */
@Serializable
data class ChatTimer(
    val id: String,
    val label: String = "",
    val note: String = "",
    @SerialName("duration_s") val durationS: Long = 0,
    @SerialName("started_at") val startedAt: Double = 0.0,
    @SerialName("ends_at") val endsAt: Double? = null,
    @SerialName("remaining_s") val remainingS: Long = 0,
    /** `running` | `paused` | `done` | `cancelled`. */
    val state: String = DONE,
    /** true = set in the phone's Clock app; false = the phone refused; null = not asked / unknown. */
    val phone: Boolean? = null,
    /** Why: `set` | `failed` | `deferred` (the app was in the background; it may still start it) | null. */
    @SerialName("phone_state") val phoneState: String? = null,
    @SerialName("conversation_id") val conversationId: String? = null,
    @SerialName("message_id") val messageId: String? = null,
    @SerialName("server_now") val serverNow: Double? = null,
) {
    companion object {
        const val RUNNING = "running"
        const val PAUSED = "paused"
        const val DONE = "done"
        const val CANCELLED = "cancelled"
    }
}

/** The countdown logic of the timer card, pure (tested in commonTest). */
object ChatTimers {

    /** Seconds left at [nowS] (epoch seconds), rounded up: «0:01» until the very end. */
    fun remaining(t: ChatTimer, nowS: Double): Long = when (t.state) {
        ChatTimer.RUNNING -> t.endsAt?.let { max(0.0, ceil(it - nowS)).toLong() } ?: 0
        ChatTimer.PAUSED -> max(0, t.remainingS)
        else -> 0
    }

    /** The state to show: a running timer at zero is finished (the server marks it a second later). */
    fun state(t: ChatTimer, nowS: Double): String =
        if (t.state == ChatTimer.RUNNING && remaining(t, nowS) <= 0) ChatTimer.DONE else t.state

    /** 0…1, how much of the timer has gone. */
    fun progress(t: ChatTimer, nowS: Double): Float {
        if (t.durationS <= 0 || state(t, nowS) == ChatTimer.DONE) return 1f
        return (1f - remaining(t, nowS).toFloat() / t.durationS).coerceIn(0f, 1f)
    }

    /** «9:00», «1:05:09». */
    fun clock(seconds: Long): String {
        val s = max(0, seconds)
        val h = s / 3600
        val m = (s % 3600) / 60
        val sec = (s % 60).toString().padStart(2, '0')
        return if (h > 0) "$h:${m.toString().padStart(2, '0')}:$sec" else "$m:$sec"
    }

    /** «Annulla» is offered while the timer counts (or is paused) in a writable chat. */
    fun cancellable(t: ChatTimer, nowS: Double): Boolean =
        state(t, nowS) == ChatTimer.RUNNING || state(t, nowS) == ChatTimer.PAUSED

    /** [incoming] replaces the timer with the same id, new ones are appended. */
    fun merge(current: List<ChatTimer>, incoming: List<ChatTimer>): List<ChatTimer> {
        if (incoming.isEmpty()) return current
        val byId = incoming.associateBy { it.id }
        val kept = current.map { byId[it.id] ?: it }
        return kept + incoming.filter { n -> current.none { it.id == n.id } }
    }
}
