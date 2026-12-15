// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.conversation

import androidx.lifecycle.viewModelScope
import io.github.enricof64.eri.chat.conversation.ConversationViewModel.Companion.CHAT_CLIENT
import io.github.enricof64.eri.chat.conversation.ConversationViewModel.Companion.ERROR_REPLY_NOT_FOUND
import io.github.enricof64.eri.chat.conversation.ConversationViewModel.Companion.TITLE_POLL_MS
import io.github.enricof64.eri.chat.data.HistorySource
import io.github.enricof64.eri.chat.offline.PendingTurn
import io.github.enricof64.eri.shared.device.DeviceTool
import io.github.enricof64.eri.shared.device.DeviceToolResult
import io.github.enricof64.eri.shared.history.TurnStatus
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.model.ServerMessage
import io.github.enricof64.eri.shared.model.WsProtocol
import io.github.enricof64.eri.shared.net.AssistFrame
import io.github.enricof64.eri.shared.net.AssistTransport
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.withLock
import kotlinx.serialization.json.JsonObject

// The Assist socket: connecting and handling every server message and turn state.
// Extensions of ConversationViewModel, split from the class file: no behaviour change.

/** A bubble drawn as running that no live job of this screen is writing (SPEC §16.8). */
internal fun ConversationViewModel.staleTurn(s: ConversationState): Boolean =
    ConversationReducer.stale(s) && regenJob?.isActive != true && localJob?.isActive != true

internal suspend fun ConversationViewModel.connected(): AssistTransport = connectLock.withLock {
    connection?.let { return it }
    // client = "chat" on EVERY connection: otherwise the server files the
    // turns under the daily "assistant" conversation (SPEC §16.5).
    val base = hello(sessionId)
    // resuming a turn the server may hold (§219): the hello names the conversation, which already exists
    // there (never a local, not yet synced one), so the answer to the server's call is matched to it
    val resumeCid = _state.value.conversation?.id
        ?.takeIf { (restartNoticed || !pendingResults.isEmpty) && !it.startsWith(PendingTurn.LOCAL_PREFIX) }
    if (temporaryMode) {
        // the window of a lost connection (SPEC §713): past it the server has dropped the session, there is nothing to take up
        if (temporaryLostAt >= 0L && nowMs() - temporaryLostAt > io.github.enricof64.eri.chat.temporary.RECONNECT_WINDOW_MS) {
            endTemporary(io.github.enricof64.eri.chat.temporary.TemporaryEnd.CONNECTION_LOST)
        }
        if (_temporaryStatus.value.over) throw TemporaryRefused(_temporaryStatus.value.end!!, _temporaryStatus.value.errorCode)
        tempReady = kotlinx.coroutines.CompletableDeferred()
    }
    val conn = connect(if (temporaryMode) temporaryHello(base, listOfNotNull(if (phoneTimer != null) PhoneTimer.SPEC else null, phoneLocation?.spec())) else base.copy(client = CHAT_CLIENT, conversationId = base.conversationId ?: resumeCid,
        deviceTools = listOfNotNull(if (phoneTimer != null) PhoneTimer.SPEC else null, phoneLocation?.spec())))
    connection = conn
    reader = viewModelScope.launch {
        try {
            conn.incoming.collect { frame ->
                if (frame !is AssistFrame.Message) return@collect // tts=false: no audio
                onServer(conn, frame.message)
            }
        } catch (e: CancellationException) {
            throw e
        } catch (_: Exception) {
            // closed or broken socket: handled below like a normal close
        } finally {
            if (connection === conn) connection = null
            // The server keeps answering a chat turn without us (SPEC §16.8):
            // not an error — reconnect and re-attach to it.
            if (temporaryMode) onTemporaryDropped()
            val s = _state.value
            if (s.busy && s.turnId != null && s.conversation != null) {
                _state.update { ConversationReducer.detached(it) }
                if (reattachJob?.isActive != true && canReconnectNow) scheduleReattach()
            } else {
                _state.update { ConversationReducer.disconnected(it, texts.connectionLost) }
            }
        }
    }
    if (temporaryMode) {
        try { awaitTemporaryReady() } catch (e: Exception) {
            // refused, or no `ready` in time: nothing was sent
            if (connection === conn) { connection = null; reader?.cancel(); runCatching { conn.close() } }
            throw e
        }
    }
    conn
}

internal suspend fun ConversationViewModel.onServer(conn: AssistTransport, raw: ServerMessage) {
    // a known error code in the user's language (e.g. the provider's budget is used up)
    val m = if (raw is ServerMessage.Error) texts.errorText(raw.code)?.let { raw.copy(message = it) } ?: raw else raw
    if (temporaryMode) {
        if (m is ServerMessage.Ready) { sessionId = m.sessionId; onTemporaryReady(m); return }
        if (m is ServerMessage.Error && tempReady?.isCompleted == false) {
            // the server answered the hello with an error: nothing was sent (an unknown session = the chat is over)
            if (m.code == "session.not_found") {
                endTemporary(io.github.enricof64.eri.chat.temporary.TemporaryEnd.CONNECTION_LOST)
                tempReady?.completeExceptionally(TemporaryRefused(io.github.enricof64.eri.chat.temporary.TemporaryEnd.CONNECTION_LOST, m.code))
            } else refuseTemporary(io.github.enricof64.eri.chat.temporary.TemporaryEnd.REFUSED, m.code)
            return
        }
    }
    if (m is ServerMessage.TurnState) {
        onTurnState(m.toStatus())
        return
    }
    if (m is ServerMessage.Error) {
        // SPEC §217: the server restarts. Not a failure: the turn stays on screen as «reconnecting»,
        // its text stays in the outbox, and the close that follows reattaches with a longer back-off.
        if (WsProtocol.isRestart(m.code)) {
            restartNoticed = true
            _state.update { ConversationReducer.detached(it) }
            return
        }
        // the answer to the results we just sent again, from a server with no turn for them
        // (the flag of §219 is off, or it restarted without a row): the turn's fate comes from `attach`
        if (m.code == WsProtocol.ERROR_ACTION_UNEXPECTED && resentResults) {
            resentResults = false
            pendingResults.clear()
            return
        }
    }
    when (m) {
        is ServerMessage.Ready -> sessionId = m.sessionId
        // Only `set_timer` (SPEC §33) and `current_location` (SPEC §40) are
        // declared; anything else is answered anyway so the turn never hangs.
        is ServerMessage.DeviceActionRequest -> {
            if (temporaryMode && !askPhone(m)) {
                // SPEC §713 (B8): a phone action in a temporary chat runs only after the person's yes
                answerAction(conn, ClientMessage.ActionResult(m.id, ok = false, error = "the person said no"))
                return
            }
            val loc = phoneLocation
            val host = hostActions
            if (host != null) {
                // the host's own tools: off the socket reader (a location read can wait on a permission dialog)
                viewModelScope.launch { answerAction(conn, host(m.id, m.name, m.args)) }
            } else if (loc != null && m.name == loc.name) {
                // off the socket reader: the read can take ~5 s (or a permission dialog)
                viewModelScope.launch {
                    val res = locationResult(loc, m.id, m.args)
                    answerAction(conn, res)              // socket gone: sent again after the reconnect
                }
            } else {
                val call = phoneTimer
                val args = if (m.name == PhoneTimer.NAME) PhoneTimer.parse(m.args) else null
                val result = when {
                    call == null || m.name != PhoneTimer.NAME ->
                        ClientMessage.ActionResult(m.id, ok = false, error = texts.unsupportedDeviceAction)
                    args == null -> ClientMessage.ActionResult(m.id, ok = false, error = "invalid arguments")
                    else -> setTimerAction(m.id, m.args, args.first, args.second, call)
                }
                answerAction(conn, result)
            }
        }
        is ServerMessage.ArtifactStored -> {
            val cid = m.artifact.conversationId ?: _state.value.conversation?.id
            _events.tryEmit(ConversationEvent.ArtifactStored(m.artifact.copy(conversationId = cid)))
        }
        is ServerMessage.ApprovalRequested -> {
            _approvals.update { InlineApprovalsUi.received(it, m.approval, m.conversationId, _state.value.conversation?.id) }
            return
        }
        is ServerMessage.ApprovalUpdated -> {
            _approvals.update { InlineApprovalsUi.received(it, m.approval, m.conversationId, _state.value.conversation?.id) }
            return
        }
        // SPEC §153.1: the chat on screen changed outside our stream: check what is new
        is ServerMessage.ConversationUpdated -> {
            // SPEC §915: a board card changed: draw its snapshot, no reload (every card change announces)
            if (m.reason == REASON_BOARD_UPDATE && m.board != null) { onBoardUpdate(m.board!!); return }
            if (m.conversationId == _state.value.conversation?.id) scheduleLiveCheck(m.conversationId, 0)
            return
        }
        else -> Unit
    }
    val before = _state.value
    _state.update { ConversationReducer.onServer(it, m) }
    // the turn is over for the server: its results will never be asked for again
    if (m is ServerMessage.Done || m is ServerMessage.Error) { pendingResults.clear(); resentResults = false }
    if (m is ServerMessage.Done) { outboxRemove(m.turnId); offlineQueue?.settled(m.turnId) }
    if (m is ServerMessage.Error && before.busy && (m.turnId == null || m.turnId == before.turnId)) {
        // the server refused or failed the turn: it stores nothing, the text goes back
        val turn = before.turnId
        if (turn != null) offlineQueue?.settled(turn)  // its text goes back to the composer below: not a message to look up later
        val pending = turn?.let { t -> outboxStore.load().firstOrNull { it.turnId == t } }
        outboxRemove(turn)
        if (pending != null) handBack(pending.text)
        // SPEC §350.2: the quoted message is gone for the server (404): said once, the text is back in the composer
        if (m.code == ERROR_REPLY_NOT_FOUND) {
            _replyTo.value = null
            _events.tryEmit(ConversationEvent.Notice(texts.replyNotFound.ifBlank { m.message }))
        }
    }
    if (temporaryMode && m is ServerMessage.Done && m.turnId == before.turnId) _state.update { tempTree.finish(it, m.turnId) }
    if (m is ServerMessage.Done && m.turnId == before.turnId) {
        val cid = m.conversationId ?: _state.value.conversation?.id ?: return
        if (m.timings?.paid != null) refreshPaidTotal(cid)
        refreshAfterTurn(cid)
        // SPEC §153.1: the turn may have started background work: keep watching for its result
        endedTurnId = m.turnId
        if (!m.cancelled) scheduleLiveCheck(cid, 0)
    }
}

/** SPEC §40: the phone's position for the server; never kept, never shown in the chat. */
internal suspend fun ConversationViewModel.locationResult(tool: DeviceTool, id: String, args: JsonObject): ClientMessage.ActionResult {
    val r = try {
        tool.execute(args)
    } catch (e: CancellationException) {
        throw e
    } catch (e: Exception) {
        DeviceToolResult.fail(e.message ?: "errore")
    }
    return ClientMessage.ActionResult(id, ok = r.ok, result = r.result, error = r.error)
}

/** Answer to `attach`: still running → keep streaming it; finished → the stored answer. */
internal suspend fun ConversationViewModel.onTurnState(st: TurnStatus) {
    val cid = st.conversationId ?: _state.value.conversation?.id ?: return
    if (_state.value.conversation?.id != cid) return
    if (st.streaming) {
        _state.update { ConversationReducer.attached(it, st) }
    } else if (!offerRetryOfInterrupted(st)) {
        _state.update { it.copy(reattaching = false) }
        refreshAfterTurn(cid)
    }
}

/**
 * SPEC §217: `turn_state` says a restart cut the turn this app sent (`error: interrupted`, with its
 * `turn_id`). The server stored the message and a «restarted» note, so the reload would call the message
 * delivered and drop it from the outbox; instead the bubble shows the cut with «Retry», which sends the same
 * turn id and text again ([retryConnection]). Returns false when it is not that case.
 */
internal suspend fun ConversationViewModel.offerRetryOfInterrupted(st: TurnStatus): Boolean {
    if (st.error != WsProtocol.ERROR_INTERRUPTED) return false
    val turn = st.turnId ?: return false
    val entry = outboxStore.load().firstOrNull { it.turnId == turn } ?: return false
    val s = _state.value
    if (s.turnId != turn || !s.busy) return false          // only the turn on screen as running
    // only when the server STORED the message (with its restart note): one it never got is sent again
    // by the outbox as before (§16.8.1), without asking
    val cid = s.conversation?.id ?: return false
    val page = try {
        source.conversation(cid, limit = HistorySource.PAGE_SIZE)
    } catch (e: CancellationException) {
        throw e
    } catch (_: Exception) {
        return false
    }
    if (!Outbox.stored(entry, ConversationReducer.loaded(s, page).messages)) return false
    interruptedEntry = entry
    pendingResults.clear()
    _state.update { ConversationReducer.connectionLost(it.copy(reattaching = false), texts.interrupted) }
    return true
}

/** After a turn: the stored branch (real ids, siblings, title) replaces the local bubbles. */
internal suspend fun ConversationViewModel.refreshAfterTurn(cid: String) {
    try {
        val keep = maxOf(HistorySource.PAGE_SIZE, _state.value.messages.size + 2)
        val page = source.conversation(cid, limit = keep.coerceAtMost(200))
        if (_state.value.conversation?.id == cid || _state.value.conversation == null) {
            _state.update { ConversationReducer.loaded(it, page).copy(busy = false, turnId = null, status = null, reattaching = false) }
            pageLoaded(page)
            settleOutbox(cid)
            refreshLiveBoards()          // SPEC §915: the answer of a board came in: its card may have ended
        }
        bus.updated(page.conversation)
        runCatching { cache.savePage(page) }
        if (page.conversation.title.isBlank()) awaitTitle(cid)
    } catch (e: CancellationException) {
        throw e
    } catch (_: Exception) {
        _state.update { ConversationReducer.fail(it, null, texts.connectionLost) }
    }
}

/** The server titles a new chat in the background after the first exchange: pick it up. */
internal fun ConversationViewModel.awaitTitle(cid: String) {
    viewModelScope.launch {
        repeat(3) {
            delay(TITLE_POLL_MS)
            val c = runCatching { source.conversation(cid, limit = 1).conversation }.getOrNull() ?: return@launch
            if (c.title.isNotBlank()) {
                if (_state.value.conversation?.id == cid) _state.update { it.copy(conversation = c) }
                bus.updated(c)
                return@launch
            }
        }
    }
}

internal suspend fun ConversationViewModel.dropConnection() {
    val c = connectLock.withLock { connection.also { connection = null } }
    reader?.cancel()
    runCatching { c?.close() }
}
