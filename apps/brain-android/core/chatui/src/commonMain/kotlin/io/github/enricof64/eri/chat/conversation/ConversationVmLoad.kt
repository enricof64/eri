// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.conversation

import androidx.lifecycle.viewModelScope
import io.github.enricof64.eri.chat.data.HistorySource
import io.github.enricof64.eri.chat.offline.PendingTurn
import io.github.enricof64.eri.shared.history.ConversationCreate
import io.github.enricof64.eri.shared.history.ConversationPatch
import io.github.enricof64.eri.shared.history.HistoryConversation
import io.github.enricof64.eri.shared.model.TurnShare
import io.github.enricof64.eri.shared.net.BrainApiException
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

// Loading, new chats and the model/paid-confirmation helpers of the open conversation.
// Extensions of ConversationViewModel, split from the class file: no behaviour change.

/** Remembers [s] for a quick reopen, unless it is mid-turn, offline or half-loaded. */
internal fun ConversationViewModel.remember(s: ConversationState) {
    val c = s.conversation ?: return
    if (s.busy || s.offlineCopy || s.loading || s.error != null || s.messages.isEmpty() || s.messages.any { it.local }) return
    snapshots[c.id] = s
}

internal suspend fun ConversationViewModel.showDiskCopy(id: String) {
    val page = runCatching { cache.loadPage(id) }.getOrNull() ?: return
    _state.update { s ->
        if (target == id && s.conversation?.id == id && s.loading && s.messages.isEmpty()) ConversationReducer.loaded(s, page).copy(loading = true) else s
    }
    OpenTrace.mark("disk copy ${page.messages.size} msgs")
}

/** [restoreReasoning]: the conversation is being opened, so its «Reason» toggle is restored. */
internal suspend fun ConversationViewModel.load(id: String, restoreReasoning: Boolean = false) {
    if (id.startsWith(PendingTurn.LOCAL_PREFIX)) {
        _state.update { it.copy(loading = false) }
        return
    }
    try {
        val page = source.conversation(id, limit = HistorySource.PAGE_SIZE)
        if (target != id) return            // another conversation was tapped meanwhile
        _state.update { ConversationReducer.loaded(it, page) }
        remember(_state.value)
        OpenTrace.mark("network ${page.messages.size} msgs")
        if (restoreReasoning) restoreReasoning(page.conversation)
        runCatching { cache.savePage(page) }
        pageLoaded(page)
        checkRunningTurn(id)
        // opened after the app was killed: a message it never got is sent again (SPEC §16.8.1)
        if (!_state.value.busy) settleOutbox(id)
        refreshPendingApprovals(id)
        // SPEC §153.1: what happens here from now on reaches this screen live
        watchLive(id)
    } catch (e: CancellationException) {
        throw e
    } catch (e: Exception) {
        if (target != id) return
        val cached = if (e.isNetwork()) runCatching { cache.loadPage(id) }.getOrNull() else null
        if (cached != null) {
            offlineQueue?.noteReachable(false)
            _state.update { ConversationReducer.loaded(it, cached, offline = true) }
            if (restoreReasoning) restoreReasoning(cached.conversation)
        } else {
            _state.update { it.copy(loading = false, error = say(e, io.github.enricof64.eri.shared.net.ChatErrorWhat.OPEN)) }
        }
    }
}

internal fun ConversationViewModel.restoreReasoning(c: HistoryConversation) {
    _reasoning.value = ReasoningToggle.initial(c, reasoningStore.get(c.id), reasoningModel, supported = true)
    _reasoningLevel.value = reasoningStore.level(c.id) ?: chatDefaults?.reasoningLevel
    _style.value = c.style ?: c.styleEffective          // SPEC §842: the chat's own stop, else its project's default
}

internal fun ConversationViewModel.applyDefaults() {
    val d = chatDefaults ?: return
    if (!inNewChat || touchedNewChat || _state.value.conversation != null) return

    if (d.reasoningDefault == true) {
        val caps = ChatModels.caps(_modelChoice.value)
        val supported = reasoningModel != null || caps?.supportsThinking == true
        // SPEC §828: the model's own default may be «off» (set where the model is configured)
        if (supported && caps?.defaultReasoningOption != io.github.enricof64.eri.shared.history.ModelThinking.OFF) _reasoning.value = true
    }
    d.reasoningLevel?.let { _reasoningLevel.value = it }

    if (d.defaultModel != null) {
        _modelChoice.update { it.copy(selected = ChatModels.validSelection(it.models, d.defaultModel, it.localModel)) }
    }
}

internal fun ConversationViewModel.sendShared(text: String, share: TurnShare?): Boolean {
    pendingShare = share
    val sent = send(text)
    if (!sent && _modelChoice.value.confirm == null) pendingShare = null
    return sent
}

internal fun ConversationViewModel.paidToConfirm(): io.github.enricof64.eri.shared.history.CodeModelInfo? {
    val mc = _modelChoice.value
    return ChatModels.needsConfirmation(mc.models, mc.selected, paidConfirmed, ChatModels.key(_state.value.conversation?.id))
}

internal fun ConversationViewModel.resetModelChoice() = _modelChoice.update { it.copy(selected = null, confirm = null, total = null) }

internal fun ConversationViewModel.refreshPaidTotal(cid: String) {
    val src = models ?: return
    if (cid.startsWith(PendingTurn.LOCAL_PREFIX) || _modelChoice.value.models.none { it.paid }) return
    viewModelScope.launch {
        val total = runCatching { src.paidUsage(cid).total }.getOrNull()
        if (_state.value.conversation?.id == cid || _state.value.conversation == null) {
            _modelChoice.update { it.copy(total = total?.takeIf { t -> t.amount > 0 }) }
        }
    }
}

internal fun ConversationViewModel.turnModel(): TurnModel = ChatModels.turnModel(_modelChoice.value, _reasoning.value, _reasoningLevel.value, reasoningModel)

/** What creates the chat of the first message: the host's request, or the project, agent and folders picked for the new chat. */
internal fun ConversationViewModel.newChatRequest(s: ConversationState): ConversationCreate =
    createRequest?.invoke(s) ?: ConversationCreate(projectId = s.newChatProjectId, agentId = s.newChatAgentId,
        knowledgeFolders = s.newChatFolders.takeIf { it.isNotEmpty() })

internal suspend fun ConversationViewModel.ensureConversation(): String {
    _state.value.conversation?.takeIf { it.id.startsWith(PendingTurn.LOCAL_PREFIX) }?.let { local ->
        val created = pendingSync?.sync()?.created?.get(local.id)
            ?: throw BrainApiException(0, "network", "offline chat not synced yet")
        val conv = source.conversation(created, limit = 1).conversation
        _state.update { it.copy(conversation = conv) }
        bus.updated(conv)
        return conv.id
    }
    _state.value.conversation?.let { return it.id }
    val created = source.createConversation(
        // AGENT_NONE goes as is: "the plain assistant, not the project's default"; a Style stop picked before the
        // first message goes with it (SPEC §842), else the server starts the chat at its project's default
        newChatRequest(_state.value).let { r -> _style.value?.let { r.copy(style = it) } ?: r },
    )
    _style.value = created.style ?: created.styleEffective
    _state.update { it.copy(conversation = created, newChatProjectId = null, newChatFolders = emptyList()) }
    // the toggle chosen before the first message belongs to the new chat
    reasoningStore.set(created.id, _reasoning.value)
    choiceStore?.set(created.id, _modelChoice.value.selected)
    paidConfirmed = ChatModels.adopt(paidConfirmed, created.id)
    bus.updated(created)
    return created.id
}

// ── regenerate, branches, promote ───────────────────────────────────────

internal fun ConversationViewModel.patch(p: ConversationPatch) {
    val cid = _state.value.conversation?.id ?: return
    viewModelScope.launch {
        try {
            val updated = source.patchConversation(cid, p)
            _state.update { it.copy(conversation = updated) }
            bus.updated(updated)
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            _events.tryEmit(ConversationEvent.Notice(describe(e)))
        }
    }
}
