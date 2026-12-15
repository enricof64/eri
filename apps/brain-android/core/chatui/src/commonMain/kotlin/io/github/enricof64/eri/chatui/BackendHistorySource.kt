// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chatui

import io.github.enricof64.eri.chat.data.HistorySource
import io.github.enricof64.eri.shared.history.CategoryCounts
import io.github.enricof64.eri.shared.history.ChatCategory
import io.github.enricof64.eri.shared.history.ConversationCreate
import io.github.enricof64.eri.shared.history.ConversationListPage
import io.github.enricof64.eri.shared.history.ConversationPage
import io.github.enricof64.eri.shared.history.ConversationPatch
import io.github.enricof64.eri.shared.history.ConversationScope
import io.github.enricof64.eri.shared.history.HistoryConversation
import io.github.enricof64.eri.shared.history.HistoryProject
import io.github.enricof64.eri.shared.history.MessagePage
import io.github.enricof64.eri.shared.history.OfflineTurnsRequest
import io.github.enricof64.eri.shared.history.OfflineTurnsResponse
import io.github.enricof64.eri.shared.history.ProjectCreate
import io.github.enricof64.eri.shared.history.ProjectPatch
import io.github.enricof64.eri.shared.history.PromoteRequest
import io.github.enricof64.eri.shared.history.PromoteResponse
import io.github.enricof64.eri.shared.history.RegenerateResponse
import io.github.enricof64.eri.shared.history.TurnStatus
import io.github.enricof64.eri.shared.net.ConversationQuery

/**
 * A [HistorySource] over a [ChatBackend], for a backend that is not the server's API: the development fixture (the
 * simulator without a server) and the fakes of the tests. The real app uses `ApiHistorySource(repository)`; this one
 * answers with what [ChatBackend] has: one page of the list (no paging cursor), no category counts, the pieces a
 * backend does not offer throw like the interface's own defaults.
 */
open class BackendHistorySource(private val backend: ChatBackend) : HistorySource {
    override suspend fun projects(scope: ConversationScope): List<HistoryProject> = backend.projects()
    override suspend fun createProject(body: ProjectCreate): HistoryProject = unsupported("projects")
    override suspend fun updateProject(id: String, body: ProjectPatch): HistoryProject = unsupported("projects")
    override suspend fun deleteProject(id: String): Unit = unsupported("projects")

    override suspend fun conversations(query: ConversationQuery): ConversationListPage {
        val rows = if (query.archived && backend.supportsLibrary) backend.archivedConversations()
        else backend.conversations(query.q, viewOf(query))
        return ConversationListPage(
            rows.filter { c ->
                (query.projectId == null || c.projectId == query.projectId) &&
                    (!query.unfiledOnly || c.projectId == null) &&
                    (query.pinned == null || c.pinned == query.pinned)
            },
        )
    }

    override suspend fun categories(scope: ConversationScope, archived: Boolean): CategoryCounts? = null

    override suspend fun conversation(id: String, beforeSeq: Int?, limit: Int): ConversationPage {
        val first = backend.page(id)
        if (beforeSeq == null) return first
        val older = backend.older(id, beforeSeq)
        return ConversationPage(first.conversation, older.messages, older.hasMore, older.nextBeforeSeq)
    }

    override suspend fun messages(id: String, beforeSeq: Int?, limit: Int): MessagePage = backend.older(id, beforeSeq)
    override suspend fun createConversation(body: ConversationCreate): HistoryConversation = backend.create(body)
    override suspend fun patchConversation(id: String, patch: ConversationPatch): HistoryConversation = acting(id) { backend.patch(id, patch) }
    override suspend fun markSeen(id: String, ts: Double) { acting(id) { backend.markSeen(id, ts) } }
    override suspend fun deleteConversation(id: String) = acting(id) { backend.delete(id) }

    /** Runs a call that acts on conversation [id] (a host that has work spaces enters the chat's space around it). */
    protected open suspend fun <T> acting(id: String, block: suspend () -> T): T = block()

    override suspend fun regenerate(id: String, model: String?, thinking: Boolean?, reasoningLevel: String?): RegenerateResponse {
        backend.regenerate(id, model, thinking, reasoningLevel)
        return RegenerateResponse()
    }

    override suspend fun switchBranch(id: String, messageId: String): ConversationPage = backend.switchBranch(id, messageId)
    override suspend fun promote(id: String, body: PromoteRequest): PromoteResponse = PromoteResponse(backend.promote(id, body))
    override suspend fun exportMarkdown(id: String): String = backend.exportMarkdown(id)
    override suspend fun turnState(id: String): TurnStatus = TurnStatus(conversationId = id)
    override suspend fun appendOfflineTurns(id: String, body: OfflineTurnsRequest): OfflineTurnsResponse = unsupported("offline turns")
    override suspend fun pendingApprovals(id: String) = backend.pendingApprovals(id)
    override suspend fun feedback(id: String, messageId: String) = backend.feedback(id, messageId)
    override suspend fun sendFeedback(id: String, messageId: String, note: String) = backend.sendFeedback(id, messageId, note)
    override suspend fun attachmentUrl(id: String): String = backend.attachmentUrl(id)
    override suspend fun timerAction(id: String, action: String) = backend.timerAction(id, action)
    override suspend fun secondOpinion(id: String, model: String, question: String) = backend.secondOpinion(id, model, question)
    override suspend fun condense(id: String) = backend.condense(id)
    override suspend fun document(docId: String, userId: String?) = backend.document(docId, userId)
    override suspend fun documentFile(fileUrl: String): ByteArray = backend.documentFile(fileUrl)
    override suspend fun chatPrefs() = backend.chatPrefs()
    override suspend fun setChatPrefs(prefs: io.github.enricof64.eri.shared.history.ChatPrefs) = backend.setChatPrefs(prefs)
    override suspend fun trash() = backend.trash()
    override suspend fun restoreFromTrash(id: String) = backend.restoreFromTrash(id)
    override suspend fun purgeFromTrash(id: String) = backend.purgeFromTrash(id)
    override suspend fun emptyTrash() = backend.emptyTrash()

    private fun unsupported(what: String): Nothing = throw UnsupportedOperationException(what)

    internal companion object {
        /** The segment and extra category of the list that a [ConversationQuery] stands for (the inverse of [ChatListView.query]). */
        fun viewOf(q: ConversationQuery): ChatListView {
            val only = q.categories.singleOrNull()
            val extra = only?.takeIf { it in ChatListView.EXTRA_CATEGORIES }
            val filter = when {
                q.voice -> ChatListFilter.VOICE
                only == ChatCategory.CHAT -> ChatListFilter.CHAT
                only == ChatCategory.CODE -> ChatListFilter.CODE
                else -> ChatListFilter.ALL
            }
            return ChatListView(filter, q.scope, extra, q.agents)
        }
    }
}
