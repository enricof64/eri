// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.conversation

import androidx.lifecycle.viewModelScope
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.net.BrainApiException
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonObject

// Clock timers set by the assistant, including the deferred ones, and pending approvals.
// Extensions of ConversationViewModel, split from the class file: no behaviour change.

/** On screen for real: this chat AND the process (Android blocks background activity starts). */
internal fun ConversationViewModel.foregroundNow(): Boolean = inForeground && (clockHost?.appInForeground() ?: true)

/**
 * The server's `set_timer`. HONEST answer: `ok` only when the Clock intent
 * was started in the foreground; in the background the timer is deferred
 * (`deferred`, not set: the server keeps its end push until the app
 * confirms a later start) or simply not set.
 */
internal suspend fun ConversationViewModel.setTimerAction(
    id: String, raw: kotlinx.serialization.json.JsonObject, seconds: Int, label: String?,
    call: suspend (Int, String?) -> String?,
): ClientMessage.ActionResult {
    val host = clockHost
    val decision = ClockTimerPolicy.onAction(foregroundNow(), PhoneTimer.ref(raw), label,
        host?.nowMs() ?: 0L, _state.value.conversation?.id, canDefer = host != null)
    return when (decision) {
        ClockTimerPolicy.OnAction.StartNow -> {
            val error = startClock(call, seconds, label)
            ClientMessage.ActionResult(id, ok = error == null, error = error)
        }
        is ClockTimerPolicy.OnAction.Defer -> {
            host!!.store.save(host.store.load().filter { it.timerId != decision.pending.timerId } + decision.pending)
            runCatching { host.showReady(decision.pending) }
            ClientMessage.ActionResult(id, ok = false, error = ClockTimerPolicy.DEFERRED,
                result = kotlinx.serialization.json.buildJsonObject {
                    put("deferred", kotlinx.serialization.json.JsonPrimitive(true))
                })
        }
        is ClockTimerPolicy.OnAction.NotSet -> ClientMessage.ActionResult(id, ok = false, error = decision.reason)
    }
}

internal suspend fun ConversationViewModel.startClock(call: suspend (Int, String?) -> String?, seconds: Int, label: String?): String? = try {
    call(seconds, label)
} catch (e: CancellationException) {
    throw e
} catch (e: Exception) {
    e.message ?: "failed"
}

/**
 * Back on screen (or the «tap to start» notification): the deferred Clock
 * timers start for the time LEFT — after the server said yes (`set`), never
 * before, so a timer gets the Clock or the server's push, not both.
 */
internal fun ConversationViewModel.startDeferredTimers() {
    val host = clockHost ?: return
    val call = phoneTimer ?: return
    if (startingDeferred || host.store.load().isEmpty()) return
    startingDeferred = true
    viewModelScope.launch {
        try {
            for (p in host.store.load()) {
                if (!foregroundNow()) break                     // gone again: next time
                if (!ClockTimerPolicy.worthStarting(p, host.nowMs())) { dropDeferred(host, p); continue }
                val confirmed = try {
                    source.timerPhone(p.timerId, "set")
                } catch (e: CancellationException) {
                    throw e
                } catch (e: BrainApiException) {
                    if (!e.isNetwork) dropDeferred(host, p)    // too late / gone: the push stays
                    continue
                } catch (e: Exception) {
                    continue                                    // unreachable: retried next time
                }
                dropDeferred(host, p)
                val left = ClockTimerPolicy.secondsLeft(confirmed)
                val error = if (left == null) "too late" else startClock(call, left, p.label)
                val card = if (error == null) confirmed else reportClockFailed(p.timerId)
                card?.let { t -> _state.update { ConversationReducer.timerChanged(it, t) } }
            }
        } finally {
            startingDeferred = false
        }
    }
}

internal fun ConversationViewModel.dropDeferred(host: ClockTimerHost, p: PendingClockTimer) {
    host.store.save(host.store.load().filter { it.timerId != p.timerId })
    runCatching { host.cancelReady(p.timerId) }
}

/** The server accepted the start but the Clock refused: give the end push back to it. */
internal suspend fun ConversationViewModel.reportClockFailed(timerId: String): io.github.enricof64.eri.shared.history.ChatTimer? {
    repeat(3) { attempt ->
        try {
            return source.timerPhone(timerId, "failed")
        } catch (e: CancellationException) {
            throw e
        } catch (e: BrainApiException) {
            if (!e.isNetwork) return null
        } catch (_: Exception) {
        }
        delay(1000L * (attempt + 1))
    }
    return null
}

// ── approvals in the conversation (SPEC §26.3) ──────────────────────────

/**
 * The pending cards of [cid] over REST (SPEC §47.2). The socket replays them
 * on `attach`/`view`, but a chat opened from a notification («Apri») or
 * after a turn that ended in the background has no socket, so a request
 * asked meanwhile was only on the phone's notification (2026-10-14).
 * Merged by id with what the socket brings; a failure changes nothing.
 */
internal suspend fun ConversationViewModel.refreshPendingApprovals(cid: String) {
    val cards = try {
        source.pendingApprovals(cid)
    } catch (e: CancellationException) {
        throw e
    } catch (_: Exception) {
        return
    }
    if (_state.value.conversation?.id != cid) return
    for (card in cards) {
        _approvals.update { InlineApprovalsUi.received(it, card, card.conversationId ?: cid, cid) }
    }
}

/**
 * Tells the server what is on screen. Only on an open socket: without one
 * the server already counts this client as gone.
 */
internal fun ConversationViewModel.sendView(conversationId: String?, visible: Boolean) {
    val c = connection ?: return
    viewModelScope.launch { runCatching { c.send(ClientMessage.View(conversationId, visible)) } }
}
