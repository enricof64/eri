// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui.offline

import io.github.enricof64.eri.chatui.ChatBackend
import io.github.enricof64.eri.chatui.ChatListFilter
import io.github.enricof64.eri.shared.history.ConversationCreate
import io.github.enricof64.eri.shared.history.ConversationPage
import io.github.enricof64.eri.shared.history.ConversationPatch
import io.github.enricof64.eri.shared.history.HistoryConversation
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.net.AssistTransport
import io.github.enricof64.eri.shared.net.BrainApiException
import kotlinx.coroutines.flow.MutableStateFlow

/** The switch of [AirplaneBackend]: `on` = the server cannot be reached. */
class Airplane(on: Boolean = true) { val on = MutableStateFlow(on) }

/**
 * DEBUG SEAM and tests: a [ChatBackend] whose server cannot be reached while [off] is true (every call that needs the network
 * fails as a dropped connection does), so the offline copy and the queue can be driven without a real network. Used by the
 * fixture run with `-eriDevAirplane YES` (SPEC §392) and by the offline tests.
 */
class AirplaneBackend(private val inner: ChatBackend, private val off: MutableStateFlow<Boolean>) : ChatBackend by inner {
    private fun gone(): Nothing = throw BrainApiException(0, "network", "airplane mode")
    private inline fun <T> net(f: () -> T): T = if (off.value) gone() else f()

    override suspend fun conversations(): List<HistoryConversation> = net { inner.conversations() }
    override suspend fun conversations(filter: ChatListFilter): List<HistoryConversation> = net { inner.conversations(filter) }
    override suspend fun search(query: String): List<HistoryConversation> = net { inner.search(query) }
    override suspend fun search(query: String, filter: ChatListFilter): List<HistoryConversation> = net { inner.search(query, filter) }
    override suspend fun page(id: String): ConversationPage = net { inner.page(id) }
    override suspend fun create(): HistoryConversation = net { inner.create() }
    override suspend fun create(body: ConversationCreate): HistoryConversation = net { inner.create(body) }
    override suspend fun connect(hello: ClientMessage.Hello): AssistTransport = net { inner.connect(hello) }
    override suspend fun patch(id: String, patch: ConversationPatch): HistoryConversation = net { inner.patch(id, patch) }
    override suspend fun delete(id: String) = net { inner.delete(id) }
    override suspend fun regenerate(id: String) = net { inner.regenerate(id) }
    override suspend fun switchBranch(id: String, messageId: String): ConversationPage = net { inner.switchBranch(id, messageId) }
    override suspend fun chatPrefs() = net { inner.chatPrefs() }
    override suspend fun conversations(q: String?, view: io.github.enricof64.eri.chatui.ChatListView): List<HistoryConversation> = net { inner.conversations(q, view) }
    override suspend fun older(id: String, beforeSeq: Int?) = net { inner.older(id, beforeSeq) }
    override suspend fun promote(id: String, request: io.github.enricof64.eri.shared.history.PromoteRequest) = net { inner.promote(id, request) }
    override suspend fun agents() = net { inner.agents() }
    override suspend fun pendingApprovals(conversationId: String) = net { inner.pendingApprovals(conversationId) }
    override suspend fun exportMarkdown(id: String) = net { inner.exportMarkdown(id) }
    override suspend fun feedback(id: String, messageId: String) = net { inner.feedback(id, messageId) }
    override suspend fun sendFeedback(id: String, messageId: String, note: String) = net { inner.sendFeedback(id, messageId, note) }
    override suspend fun attachmentBytes(id: String, thumb: Boolean) = net { inner.attachmentBytes(id, thumb) }
    override suspend fun attachmentUrl(id: String) = net { inner.attachmentUrl(id) }
    override suspend fun secondOpinion(id: String, model: String, question: String) = net { inner.secondOpinion(id, model, question) }
    override suspend fun archivedConversations() = net { inner.archivedConversations() }
    override suspend fun trash() = net { inner.trash() }
    override suspend fun restoreFromTrash(id: String) = net { inner.restoreFromTrash(id) }
    override suspend fun purgeFromTrash(id: String) = net { inner.purgeFromTrash(id) }
    override suspend fun emptyTrash() = net { inner.emptyTrash() }
    override suspend fun setChatPrefs(prefs: io.github.enricof64.eri.shared.history.ChatPrefs) = net { inner.setChatPrefs(prefs) }
    override suspend fun projects() = net { inner.projects() }
    override suspend fun chatModels() = net { inner.chatModels() }
    override suspend fun imageModels() = net { inner.imageModels() }
    override suspend fun paidUsage(conversationId: String) = net { inner.paidUsage(conversationId) }
    override suspend fun condense(id: String) = net { inner.condense(id) }
    override suspend fun regenerate(id: String, model: String?, thinking: Boolean?, reasoningLevel: String?) = net { inner.regenerate(id, model, thinking, reasoningLevel) }
}
