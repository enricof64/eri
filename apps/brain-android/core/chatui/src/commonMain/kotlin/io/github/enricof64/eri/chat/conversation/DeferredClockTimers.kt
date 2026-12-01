// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.conversation

import io.github.enricof64.eri.shared.history.ChatTimer
import kotlinx.serialization.Serializable
import kotlin.math.ceil
import kotlin.math.min

/**
 * A `set_timer` the app could NOT start when it arrived (SPEC §33.4): the app
 * was in the background, where Android blocks activity starts — the Clock
 * intent would be dropped silently. Kept until the user comes back (or taps
 * the «tap to start» notification); [endsAtMs] is the server's end time on
 * this phone's clock.
 */
@Serializable
data class PendingClockTimer(
    val timerId: String,
    val label: String? = null,
    val endsAtMs: Long,
    val deferredAtMs: Long,
    val conversationId: String? = null,
)

/** Where the deferred timers wait (a preferences file per profile; memory in tests). */
interface PendingClockTimerStore {
    fun load(): List<PendingClockTimer>
    fun save(timers: List<PendingClockTimer>)
}

class MemoryPendingClockTimerStore : PendingClockTimerStore {
    private var items: List<PendingClockTimer> = emptyList()
    override fun load() = items
    override fun save(timers: List<PendingClockTimer>) { items = timers }
}

/**
 * The Android side of a deferred Clock timer, injected in
 * [ConversationViewModel] (null = no deferral: a `set_timer` in the background
 * is simply reported as not set, and the server notifies the end).
 */
interface ClockTimerHost {
    /** The PROCESS is in the foreground (an activity of ours is on screen), not just the chat. */
    fun appInForeground(): Boolean
    fun nowMs(): Long
    val store: PendingClockTimerStore
    /** The heads-up «Timer «Pasta» pronto: tocca per avviarlo nell'orologio». */
    fun showReady(timer: PendingClockTimer)
    fun cancelReady(timerId: String)
}

/** What the `timer_id` / `ends_at` / `server_now` of a `set_timer` action say. */
data class TimerRef(val timerId: String, val endsAt: Double, val serverNow: Double)

/**
 * The decisions behind the phone's Clock timer, pure (unit-tested): ONE alert
 * per timer. Only a Clock timer actually started counts as set; anything else
 * leaves the server's end-of-timer push in place.
 */
object ClockTimerPolicy {
    /** Less than this left: not worth starting the Clock (the server refuses too). */
    const val MIN_LEFT_MS = 10_000L
    /** How long a deferred timer waits for the user to come back. */
    const val WINDOW_MS = 10 * 60_000L

    sealed interface OnAction {
        /** In the foreground: start the Clock now, report ok only if it started. */
        data object StartNow : OnAction
        /** In the background: keep it, notify, report `deferred` (not set). */
        data class Defer(val pending: PendingClockTimer) : OnAction
        /** In the background and nothing to defer: report not set. */
        data class NotSet(val reason: String) : OnAction
    }

    fun onAction(foreground: Boolean, ref: TimerRef?, label: String?, nowMs: Long,
                 conversationId: String?, canDefer: Boolean): OnAction {
        if (foreground) return OnAction.StartNow
        if (!canDefer || ref == null) return OnAction.NotSet(BACKGROUND)
        val endsAtMs = nowMs + ((ref.endsAt - ref.serverNow) * 1000).toLong()
        val p = PendingClockTimer(ref.timerId, label, endsAtMs, nowMs, conversationId)
        return if (worthStarting(p, nowMs)) OnAction.Defer(p) else OnAction.NotSet(BACKGROUND)
    }

    /** Back in the foreground: still worth asking the server to start it? */
    fun worthStarting(p: PendingClockTimer, nowMs: Long): Boolean =
        p.endsAtMs - nowMs > MIN_LEFT_MS && nowMs - p.deferredAtMs <= WINDOW_MS

    /** The Clock's length from the server's answer (its end time, its clock); null = too late. */
    fun secondsLeft(t: ChatTimer): Int? {
        val ends = t.endsAt ?: return null
        val now = t.serverNow ?: return null
        if (t.state != ChatTimer.RUNNING) return null
        val left = ceil(ends - now).toLong()
        return if (left >= 1) min(left, PhoneTimer.MAX_SECONDS.toLong()).toInt() else null
    }

    /** The notification goes away when starting it is no longer possible. */
    fun notificationTimeoutMs(p: PendingClockTimer, nowMs: Long): Long =
        maxOf(0L, min(p.endsAtMs - MIN_LEFT_MS, p.deferredAtMs + WINDOW_MS) - nowMs)

    /** The `error` of an action result the app could not honour in the background. */
    const val BACKGROUND = "app in background: the Clock timer cannot be started now"
    const val DEFERRED = "deferred: app in background, starts when the user reopens it"
}
