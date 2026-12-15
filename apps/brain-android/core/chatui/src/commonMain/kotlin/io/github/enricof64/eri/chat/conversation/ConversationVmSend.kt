// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.conversation

import androidx.lifecycle.viewModelScope
import io.github.enricof64.eri.chat.conversation.ConversationViewModel.Companion.CACHE_SNIPPETS
import io.github.enricof64.eri.chat.data.AttachmentRules
import io.github.enricof64.eri.chat.offline.ChatRoute
import io.github.enricof64.eri.chat.offline.LocalGenEvent
import io.github.enricof64.eri.chat.offline.OfflineRouter
import io.github.enricof64.eri.chat.offline.PendingTurn
import io.github.enricof64.eri.chatui.offline.PendingMessage
import io.github.enricof64.eri.shared.history.AskAnswer
import io.github.enricof64.eri.shared.history.ConversationCreate
import io.github.enricof64.eri.shared.history.HistoryConversation
import io.github.enricof64.eri.shared.localbrain.CacheSearchRequest
import io.github.enricof64.eri.shared.localbrain.LocalChatMessage
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.model.ServerMessage
import io.github.enricof64.eri.shared.net.BrainApiException
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Job
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

// Sending a turn: the outbox, the offline (local) path and stopping.
// Extensions of ConversationViewModel, split from the class file: no behaviour change.

/**
 * [secretCardId]: the turn that follows a finished secure card (SPEC §838): its text is empty, the SERVER writes the note from the card
 * row, and [shown] is only what the bubble says. Never queued, never kept in the outbox (a resend without the card id would be an empty message).
 */
internal fun ConversationViewModel.sendTurn(text: String, askAnswer: AskAnswer?, withFiles: Boolean = true, secretCardId: String? = null, shown: String? = null): Boolean {
    val clean = text.trim()
    val files = if (withFiles && secretCardId == null) _attachments.value else emptyList()
    val s = _state.value
    if ((clean.isEmpty() && files.isEmpty() && secretCardId == null) || s.busy || !(s.canSend || canQueueHere(s))) return false
    // a card belongs to the server: never answer it on the phone's own model or from a read-only copy
    if (secretCardId != null && (s.phonePick || s.offlineCopy || (s.offlineRoute != null && s.offlineRoute != ChatRoute.SERVER))) return false
    // its page is still coming (the messages shown may be a copy): the turn would answer the wrong parent
    if (s.loading && s.conversation != null) return false
    // picked in the selector: the phone answers even with the server reachable (stored there right after)
    if (s.phonePick) return sendLocal(clean, files.isNotEmpty())
    // SPEC §767: with a queue, no phone model to answer is no reason to refuse: the message waits for the server (below). The phone's model, when it is there, still answers.
    val noPhoneModel = s.offlineRoute == ChatRoute.LOCAL_NOT_INSTALLED || s.offlineRoute == ChatRoute.LOCAL_NO_MODEL
    when (s.offlineRoute) {
        ChatRoute.LOCAL_NOT_INSTALLED -> if (offlineQueue?.accepts() != true) { offline?.let { _events.tryEmit(ConversationEvent.Notice(it.texts.notInstalled)) }; return false }
        ChatRoute.LOCAL_NO_MODEL -> if (offlineQueue?.accepts() != true) { offline?.let { _events.tryEmit(ConversationEvent.Notice(it.texts.noModel)) }; return false }
        ChatRoute.LOCAL -> return sendLocal(clean, files.isNotEmpty())
        ChatRoute.SERVER, null -> Unit
    }
    val edit = _editing.value
    // SPEC §350: the quote of the composer's chip; never with an edit, a card answer, or (above) an offline/phone turn
    val reply = if (edit == null && askAnswer == null) _replyTo.value?.takeIf { it.conversationId == s.conversation?.id } else null
    val replyId = reply?.quote?.id
    _replyTo.value = null
    val turnId = newTurnId()
    // a question-card answer is never a research; the toggle waits for the next typed message
    val deep = _deepSearch.value && askAnswer == null && clean.isNotEmpty()
    // SPEC §712: the composer's image mode. The message IS the prompt: no files, no edit, no card answer; online turns only
    val imageUi = _imageMode.value
    val image = !deep && imageUi.on && askAnswer == null && clean.isNotEmpty() && files.isEmpty() && edit == null && !s.offlineCopy
    val imageModel = if (image) imageUi.model?.id else null
    val tm = turnModel()
    val before = s
    // SPEC §392: a message that can wait (no files, not an edit, not a card answer) is kept on the device from now on
    val queue = offlineQueue
    // (a picture request is never queued: it needs the server now and may cost)
    val record = if (queue != null && queue.accepts() && files.isEmpty() && edit == null && askAnswer == null && !image && secretCardId == null) PendingMessage(
        turnId = turnId, conversationId = s.conversation?.id, draftKey = if (s.conversation == null) draftKey else null,
        create = if (s.conversation == null) newChatRequest(s) else null,
        text = clean, model = tm.model, mode = if (deep) ClientMessage.Text.MODE_DEEP_RESEARCH else null, thinking = tm.thinking,
        reasoningLevel = tm.reasoningLevel, replyTo = replyId, afterSeq = ConversationReducer.shownSeq(s),
    ) else null
    if (record != null && queue != null &&
        (s.offlineCopy || noPhoneModel || queue.reachable.value == false || queue.hasWaiting(s.conversation?.id, draftKey))) {
        // the server is known to be unreachable (or earlier messages of this chat still wait): to the back of the queue, no attempt
        queue.queue(record)
        if (deep) _deepSearch.value = false
        return true
    }
    if (record != null) queue?.live(record)
    _state.update { ConversationReducer.userTurn(it, turnId, if (secretCardId != null) shown.orEmpty() else clean, files.map { f -> f.toHistory(localKey = io.github.enricof64.eri.chat.ui.AttachmentPreviewRules.localKeyFor(f)) }, editOf = edit?.id, deepResearch = deep, imageMode = image,
        reasoning = tm.thinking == true || (tm.model != null && tm.model == reasoningModel), replyTo = reply?.quote) }
    // the bytes the chips already read go with the turn; taken before the composer is emptied (that drops the cache)
    val readyBytes = if (withFiles) files.mapNotNull { f -> attachmentCache.remove(f.id)?.let { f.id to it } }.toMap() else emptyMap()
    // SPEC §666: the pictures just sent stay in memory (small, bounded) so the bubble shows them before the server copy is read back
    files.forEach { f -> readyBytes[f.id]?.let { rememberSentPreview(f, it) } }
    if (withFiles) _attachments.value = emptyList()
    _editing.value = null
    if (deep) _deepSearch.value = false
    if (image) _imageMode.update { it.copy(active = false) }
    // a temporary chat names the parent on every turn: the server's tree may be on another branch than the one shown (SPEC §713.15)
    val parentId = if (temporaryMode) (edit?.let { ConversationReducer.editParent(it) } ?: tempTree.tip(before.messages))
        else edit?.let { ConversationReducer.editParent(it) }
    val mode = if (deep) ClientMessage.Text.MODE_DEEP_RESEARCH else if (image) ClientMessage.Text.MODE_IMAGE else null
    val share = pendingShare.also { pendingShare = null }
    viewModelScope.launch {
        var textSent = false
        var chatId: String? = s.conversation?.id
        try {
            // SPEC §713: a temporary chat has no conversation: nothing is created, nothing is named, nothing is kept in the outbox
            val cid = if (temporaryMode) null else ensureConversation()
            chatId = cid
            if (cid != null) queue?.adopt(turnId, cid)
            // kept until the conversation shows it (SPEC §16.8.1); what the offline queue keeps (record != null) is not kept twice,
            // but what it cannot (a file, an edit, a card answer, a picture request) goes in the outbox even with a queue (SPEC §714)
            if (cid != null && (record == null || queue == null) && secretCardId == null) outboxPut(OutboxEntry(turnId, cid, clean, parentId, tm.model, askAnswer, mode, tm.thinking, tm.reasoningLevel,
                hadFiles = files.isNotEmpty(), sentAtMs = nowMs(), replyTo = replyId, imageModel = imageModel))
            val conn = connected()
            for (f in files) {
                val bytes = readyBytes[f.id] ?: readAttachment(f)
                for (m in AttachmentRules.messages(turnId, bytes)) conn.send(m)
            }
            textSent = true
            conn.send(
                ClientMessage.Text(
                    turnId = turnId,
                    text = clean,
                    conversationId = cid,
                    parentId = parentId,
                    model = tm.model,
                    askAnswer = askAnswer,
                    mode = mode,
                    thinking = tm.thinking,
                    reasoningLevel = tm.reasoningLevel,
                    share = share,
                    replyTo = replyId,
                    imageModel = imageModel,
                    // a temporary chat has no conversation to hold its agent: it names it on every turn (SPEC §713.13)
                    agentId = if (temporaryMode) s.agentId else null,
                    secretCardId = secretCardId,
                ),
            )
            if (files.isNotEmpty()) releaseAttachments?.invoke(files)
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            dropConnection()
            outboxRemove(turnId)
            // with an offline queue the files stay in the composer: nothing else keeps them (SPEC §392.3)
            if (queue != null && files.isNotEmpty() && isUnreachable(e)) { queue.noteReachable(false); _attachments.value = files }
            // Android: when the phone's model can answer, it does (never on both, never also queued); only without it the text waits
            val phone = offline != null && isUnreachable(e) && edit == null && files.isEmpty() && fallBackToLocal()
            if (!phone && record != null && queue != null && isUnreachable(e)) {
                // SPEC §392: the connection is gone. The text is kept and sent when it is back; if it may already have gone out, it is looked up first
                queue.noteReachable(false)
                queue.queue(record.copy(conversationId = chatId, draftKey = if (chatId == null) record.draftKey else null,
                    create = if (chatId == null) record.create else null), sent = textSent, cause = e)
                _state.update { it.copy(messages = before.messages, busy = false, turnId = null, status = null, reattaching = false, error = null) }
                return@launch
            }
            queue?.settled(turnId)
            // The server cannot be reached: the same turn is answered on the phone (never on both).
            if (phone) {
                localJob = currentCoroutineContext()[Job]
                runLocal(turnId, clean)
            } else {
                _state.update { ConversationReducer.fail(it, turnId, say(e, io.github.enricof64.eri.shared.net.ChatErrorWhat.SEND)) }
                handBack(clean)
            }
        }
    }
    return true
}

/** SPEC §392: a new message may be written although the chat on screen is the offline copy: it waits in the queue. */
internal fun ConversationViewModel.canQueueHere(s: ConversationState): Boolean =
    offlineQueue?.accepts() == true && s.offlineCopy && !s.loading && s.conversation?.readOnly != true &&
        (s.conversation == null || s.conversation.effectiveCategory in ConversationState.CONTINUABLE)

/** A page of [cid] was loaded from the server: the queue forgets the live messages it already holds and knows the server answers. */
internal fun ConversationViewModel.pageLoaded(page: io.github.enricof64.eri.shared.history.ConversationPage) {
    val queue = offlineQueue ?: return
    queue.noteReachable(true)
    queue.reconcile(page.conversation.id, page.messages.map(ConversationReducer::fromArchive))
}

// ── messages the server has not stored yet (SPEC §16.8.1) ───────────────

internal fun ConversationViewModel.outboxPut(e: OutboxEntry) = outboxStore.save(Outbox.put(outboxStore.load(), e, nowMs()))

internal fun ConversationViewModel.outboxRemove(turnId: String?) {
    if (turnId == null) return
    val all = outboxStore.load()
    if (all.any { it.turnId == turnId }) outboxStore.save(all.filterNot { it.turnId == turnId })
}

/** A message that will not be answered goes back in the composer, so it is never lost. */
internal fun ConversationViewModel.handBack(text: String) {
    if (text.isBlank()) return
    _draft.value = text
    if (texts.notDelivered.isNotBlank()) _events.tryEmit(ConversationEvent.Notice(texts.notDelivered))
}

/**
 * After [cid] was reloaded from the server: a message of it still pending
 * here is either in the reloaded branch (stored: forgotten), or the server
 * never got it — a restart, a socket that died with the message in it —
 * and it is sent again with the same turn id (the server answers a turn
 * id it already has by attaching to it, never twice), or, when too old,
 * handed back in the composer. Before this, the reload just dropped it.
 */
internal fun ConversationViewModel.settleOutbox(cid: String) {
    val entry = Outbox.of(outboxStore.load(), cid) ?: return
    val s = _state.value
    if (s.conversation?.id != cid || s.offlineCopy) return
    if (s.busy && s.turnId == entry.turnId) return       // still in flight here
    when (Outbox.decide(entry, s.messages, nowMs())) {
        OutboxAction.DELIVERED -> outboxRemove(entry.turnId)
        OutboxAction.RESEND -> resend(entry)
        OutboxAction.RESTORE -> {
            outboxRemove(entry.turnId)
            if (!s.busy) handBack(entry.text)
        }
    }
}

internal fun ConversationViewModel.resend(entry: OutboxEntry) {
    if (_state.value.busy) return                       // another turn runs: next reload
    pendingResults.clear()                              // the turn runs again from scratch: new action ids
    outboxPut(entry.copy(attempts = entry.attempts + 1))
    _state.update { ConversationReducer.resending(it, entry.turnId, entry.text) }
    viewModelScope.launch {
        try {
            connected().send(
                ClientMessage.Text(
                    turnId = entry.turnId,
                    text = entry.text,
                    conversationId = entry.conversationId,
                    parentId = entry.parentId,
                    model = entry.model,
                    askAnswer = entry.askAnswer,
                    mode = entry.mode,
                    thinking = entry.thinking,
                    reasoningLevel = entry.reasoningLevel,
                    replyTo = entry.replyTo,
                    imageModel = entry.imageModel,
                ),
            )
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            // still unreachable: the bubble offers «Retry», which reloads and settles again
            dropConnection()
            _state.update { ConversationReducer.connectionLost(it, describe(e)) }
        }
    }
}

// ── offline (SPEC §16.9) ────────────────────────────────────────────────

internal suspend fun ConversationViewModel.fallBackToLocal(): Boolean {
    val o = offline ?: return false
    o.reachability.markServerFailure()
    val route = OfflineRouter.decide(false, runCatching { o.brain.availability() }.getOrNull())
    _state.update { it.copy(offlineRoute = route) }
    return route == ChatRoute.LOCAL
}

internal fun ConversationViewModel.isUnreachable(e: Throwable): Boolean = if (e is BrainApiException) e.isNetwork else true

internal fun ConversationViewModel.sendLocal(text: String, hasFiles: Boolean): Boolean {
    val o = offline ?: return false
    if (hasFiles || text.isEmpty()) {
        _events.tryEmit(ConversationEvent.Notice(o.texts.noAttachments))
        return false
    }
    val turnId = newTurnUuid()
    _editing.value = null
    _replyTo.value = null            // SPEC §350: an offline / phone turn carries no quote
    _state.update { ConversationReducer.userTurn(it, turnId, text) }
    localJob = viewModelScope.launch { runLocal(turnId, text) }
    return true
}

/**
 * One turn on the phone: the brain cache first (a few snippets into the
 * prompt), then the borrowed model, streamed. The answer is cited ("from
 * the cache of …"), shown, and queued to be stored on the server later.
 */
internal suspend fun ConversationViewModel.runLocal(turnId: String, question: String) {
    val o = offline ?: return
    val askedAt = o.now()
    val before = _state.value
    val history = before.messages
        .filter { it.turnId != turnId && !it.isError && !it.streaming && it.text.isNotBlank() }
        .map { LocalChatMessage(if (it.role == Role.USER) "user" else "assistant", it.text) }
    val snippets = try {
        o.brain.search(CacheSearchRequest(question, limit = CACHE_SNIPPETS, server = o.ownerServer, userId = o.ownerUserId))
    } catch (e: CancellationException) {
        throw e
    } catch (_: Exception) {
        emptyList()
    }
    val built = o.prompt.build(o.texts.system, o.texts.cacheHeader, history, question, snippets, o.texts.date)
    val out = StringBuilder()
    var failure: String? = null
    var modelName: String? = null
    try {
        o.brain.generate(built.request).collect { ev ->
            when (ev) {
                is LocalGenEvent.Text -> {
                    out.append(ev.piece)
                    _state.update { ConversationReducer.onServer(it, ServerMessage.TextDelta(turnId, ev.piece)) }
                }
                is LocalGenEvent.Done -> modelName = localModelName ?: ev.done.backend
                is LocalGenEvent.Failed -> failure = ev.error.message.ifBlank { ev.error.code }
            }
        }
    } catch (e: CancellationException) {
        failure = null  // stopped by the user: keep what was written
    }
    withContext(NonCancellable) {
        val text = out.toString().trim()
        if (failure != null || text.isEmpty()) {
            _state.update { ConversationReducer.fail(it, turnId, o.texts.failed) }
            return@withContext
        }
        val answer = o.citation(built.used)?.let { "$text\n\n*$it*" } ?: text
        val placeholder = before.conversation ?: HistoryConversation(
            id = PendingTurn.LOCAL_PREFIX + newTurnUuid(),
            title = question.take(60),
            projectId = before.newChatProjectId,
            channel = "app",
            category = "chat",
            agentId = before.newChatAgentId?.takeIf { it != ConversationState.AGENT_NONE },
            createdAt = askedAt,
            updatedAt = askedAt,
        )
        val model = o.modelLabel(modelName)
        _state.update { st ->
            st.copy(
                conversation = st.conversation ?: placeholder,
                newChatProjectId = null,
                messages = st.messages.map { m ->
                    when {
                        m.turnId != turnId -> m
                        m.role == Role.ASSISTANT -> m.copy(text = answer, streaming = false, offline = true, model = model)
                        else -> m.copy(offline = true)
                    }
                },
                busy = false, turnId = null, status = null,
            )
        }
        val cid = _state.value.conversation?.id ?: placeholder.id
        o.queue.add(
            PendingTurn(
                turnId = turnId, conversationId = cid,
                projectId = placeholder.projectId.takeIf { cid == placeholder.id },
                agentId = before.newChatAgentId.takeIf { cid == placeholder.id },
                question = question, answer = answer, askedAt = askedAt, answeredAt = o.now(), model = model,
            ),
        )
    }
    if (o.reachability.online()) syncPending()
}

/** Stores the queued offline turns; the conversation on screen then shows the server's copy. */
internal suspend fun ConversationViewModel.syncPending() {
    val o = offline ?: return
    val sync = pendingSync ?: return
    if (_state.value.busy) return    // the running turn is queued when it ends, then synced
    val report = if (o.queue.all().isEmpty()) null else sync.sync()
    val cur = _state.value.conversation
    val mapped = cur?.let { report?.created?.get(it.id) }
    when {
        mapped != null -> {
            _state.update { it.copy(conversation = it.conversation?.copy(id = mapped)) }
            reload()
        }
        cur != null && (cur.id in report?.touched.orEmpty() || _state.value.offlineCopy || _state.value.error != null) -> reload()
    }
    report?.touched?.forEach { id ->
        runCatching { source.conversation(id, limit = 1).conversation }.getOrNull()?.let { bus.updated(it) }
    }
}

/**
 * «Stop» with no WebSocket turn of ours: a regenerate (REST) or a bubble
 * left drawn as running. A turn the server still runs is attached and
 * cancelled; either way the stored branch replaces what is on screen.
 */
internal fun ConversationViewModel.stopUntracked() {
    val cid = _state.value.conversation?.id ?: return
    viewModelScope.launch {
        runCatching {
            val st = source.turnState(cid)
            val running = st.turnId
            if (st.streaming && running != null) {
                reattachJob?.cancel()
                val conn = connected()
                conn.send(ClientMessage.Attach(cid))
                conn.send(ClientMessage.Cancel(running))
            }
        }
        regenJob?.cancel()
        refreshAfterTurn(cid)
    }
}

// ── in-chat voice mode ──────────────────────────────────────────────────
