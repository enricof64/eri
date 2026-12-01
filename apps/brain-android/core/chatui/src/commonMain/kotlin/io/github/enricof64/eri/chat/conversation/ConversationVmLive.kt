// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.conversation

import androidx.lifecycle.viewModelScope
import io.github.enricof64.eri.chat.conversation.ConversationViewModel.Companion.LIVE_POLL_MS
import io.github.enricof64.eri.chat.conversation.ConversationViewModel.Companion.REATTACH_TRIES
import io.github.enricof64.eri.chat.conversation.ConversationViewModel.Companion.RESTART_REATTACH_TRIES
import io.github.enricof64.eri.chat.data.HistorySource
import io.github.enricof64.eri.shared.history.TurnStatus
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.net.AssistTransport
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

// Live turns: polling, re-attaching a dropped socket and answering device actions.
// Extensions of ConversationViewModel, split from the class file: no behaviour change.

/**
 * Checks `GET …/turn` for the chat on screen — and keeps checking while
 * background work is still to come there. Only then is the socket opened
 * (opening a chat opens none): the server pushes `conversation_updated` and
 * streams the turn it starts here when the job is done.
 */
internal fun ConversationViewModel.watchLive(cid: String) {
    if (!inForeground) return
    scheduleLiveCheck(cid, 0)
}

internal fun ConversationViewModel.scheduleLiveCheck(cid: String, delayMs: Long) {
    liveJob?.cancel()
    liveJob = viewModelScope.launch {
        if (delayMs > 0) delay(delayMs)
        liveCheck(cid)
    }
}

internal suspend fun ConversationViewModel.liveCheck(cid: String) {
    val st = try {
        source.turnState(cid)
    } catch (e: CancellationException) {
        throw e
    } catch (_: Exception) {
        null
    }
    val s = _state.value
    if (s.conversation?.id != cid || s.offlineCopy) return
    if (st != null) {
        val newer = st.lastSeq > ConversationReducer.shownSeq(s)
        when {
            // a turn the server started here (a job's continuation): show it live
            st.streaming && !s.busy && st.turnId != endedTurnId -> {
                if (st.serverTurn) reloadKeepingLive(cid)
                _state.update { ConversationReducer.attached(it, st, stillReconnecting = true) }
                scheduleReattach()
            }
            // the entry that turn answers arrived while it already streams here
            s.busy && TurnStatus.isServerTurn(s.turnId) && newer -> reloadKeepingLive(cid)
            !st.streaming && !s.busy && newer -> refreshAfterTurn(cid)
        }
        if (st.bgPending > 0 && connection == null && inForeground && networkUp) {
            try {
                connected().send(ClientMessage.View(cid, visible = true))
            } catch (e: CancellationException) {
                throw e
            } catch (_: Exception) {
                // no socket: the poll still finds what changed
            }
        }
    }
    // again only while work is still to come here, or a turn streams that no socket of ours follows
    val again = st != null && (st.bgPending > 0 || (st.streaming && connection == null))
    if (again && inForeground) scheduleLiveCheck(cid, LIVE_POLL_MS)
}

internal suspend fun ConversationViewModel.reloadKeepingLive(cid: String) {
    val keep = maxOf(HistorySource.PAGE_SIZE, _state.value.messages.size + 2).coerceAtMost(200)
    val page = runCatching { source.conversation(cid, limit = keep) }.getOrNull() ?: return
    if (_state.value.conversation?.id == cid) _state.update { ConversationReducer.loadedKeepingLive(it, page) }
}

/**
 * Picks up a turn left without its socket (app back on screen, network
 * back): re-attaches to it, or retries one whose connection was lost.
 * Returns false when there is none.
 */
internal fun ConversationViewModel.resumeDetachedTurn(): Boolean {
    val s = _state.value
    if (s.conversation == null || !canReconnectNow) return false
    return when {
        s.lostTurnId != null -> { retryConnection(); true }
        s.reattaching || (s.busy && s.turnId != null && connection == null) -> {
            _state.update { ConversationReducer.detached(it) }
            if (reattachJob?.isActive != true) scheduleReattach()
            true
        }
        else -> false
    }
}

/** After loading [cid]: if a turn of it is still running on the server, show it and re-attach. */
internal suspend fun ConversationViewModel.checkRunningTurn(cid: String) {
    val st = try {
        source.turnState(cid)
    } catch (e: CancellationException) {
        throw e
    } catch (_: Exception) {
        return
    }
    val s = _state.value
    if (s.conversation?.id != cid) return
    if (st.streaming) {
        if (s.busy && s.turnId != null && connection != null) return            // already streaming it here
        _state.update { ConversationReducer.attached(it, st, stillReconnecting = true) }
        scheduleReattach()
    } else if (s.reattaching || s.lostTurnId != null || staleTurn(s)) {
        // it finished while we were away: show the stored answer (steps included)
        // or a bubble left drawn as running: show the stored answer
        refreshAfterTurn(cid)
    }
}

/** The turn [turnId] is on screen as running: if the server says it ended, show the stored answer. */
internal suspend fun ConversationViewModel.checkFinishedTurn(cid: String, turnId: String) {
    val st = runCatching { source.turnState(cid) }.getOrNull() ?: return
    val s = _state.value
    if (s.conversation?.id != cid || s.turnId != turnId) return
    if (!st.streaming && st.turnId == turnId) refreshAfterTurn(cid)
}

/**
 * Reconnects and sends `attach`, a few times with back-off. When the socket
 * cannot be opened, `GET …/turn` says whether the turn already ended (then
 * the stored answer is shown). Only after [REATTACH_TRIES] failures on
 * screen and online is the turn marked as lost (with «Retry»); in the
 * background or offline it just waits for [onForeground] / [onConnectivity].
 */
internal fun ConversationViewModel.scheduleReattach() {
    val cid = _state.value.conversation?.id ?: return
    reattachJob?.cancel()
    // a restart takes 15-20 s: more tries, a jittered exponential pause capped at 30 s (SPEC §217)
    val tries = if (restartNoticed) RESTART_REATTACH_TRIES else REATTACH_TRIES
    reattachJob = viewModelScope.launch {
        repeat(tries) { attempt ->
            if (attempt > 0) delay(if (restartNoticed) restartBackoff.next() else ReattachPolicy.pauseBeforeMs(attempt))
            val s = _state.value
            if (!s.reattaching || s.conversation?.id != cid) return@launch
            if (!canReconnectNow) return@launch          // resumed by onForeground / onConnectivity
            val ok = try {
                val conn = connected()
                resendPendingResults(conn)
                conn.send(ClientMessage.Attach(cid))
                restartNoticed = false
                restartBackoff.reset()
                true
            } catch (e: CancellationException) {
                throw e
            } catch (_: Exception) {
                dropConnection()
                false
            }
            if (ok) return@launch
            // no socket: the REST view of the turn may still tell that it is over
            val st = try {
                source.turnState(cid)
            } catch (e: CancellationException) {
                throw e
            } catch (_: Exception) {
                null
            }
            if (st != null && !st.streaming) {
                if (!offerRetryOfInterrupted(st)) refreshAfterTurn(cid)
                return@launch
            }
        }
        if (!canReconnectNow) return@launch
        _state.update { s -> if (s.reattaching && s.conversation?.id == cid) ConversationReducer.connectionLost(s, texts.reconnectFailed) else s }
    }
}

/** Answers a `device_action`: kept until the turn ends, so a socket that died with it does not lose it. */
internal suspend fun ConversationViewModel.answerAction(conn: AssistTransport, result: ClientMessage.ActionResult) {
    pendingResults.remember(result)
    // the phone's read can outlive its socket (a location fix, a permission dialog): the answer goes to the
    // connection that is current NOW; with none, resendPendingResults sends it on the next one
    val target = if (connection === conn) conn else connection ?: return
    if (target !== conn) resentResults = true       // a server with no turn for it answers action.unexpected
    try {
        target.send(result)
    } catch (e: CancellationException) {
        throw e
    } catch (_: Exception) {
        // the socket is gone too: resendPendingResults sends it on the next one
    }
}

/**
 * After a reconnect, hello first, then the phone's unconfirmed answers (same action `id`s),
 * then `attach`: with the server's suspended turns on (§219) the result resumes the turn on this
 * socket and `attach` finds it running; an answer the server already handled is ignored there
 * (B9). Order matters: after `attach` the app would settle the turn as ended before the
 * resumed stream arrives.
 */
internal suspend fun ConversationViewModel.resendPendingResults(conn: AssistTransport) {
    for (r in pendingResults.all()) {
        conn.send(r)
        resentResults = true
    }
}
