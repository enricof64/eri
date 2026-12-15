// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.data

import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.shared.history.CategoryCounts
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
 * What the view models need from the history API (SPEC §16). An interface so
 * that they are tested with a fake, without network or Android.
 */
interface HistorySource {
    suspend fun projects(scope: ConversationScope): List<HistoryProject>
    /** SPEC §78: chat folders of every space (work ones carry `space`). */
    suspend fun projectsEverywhere(): List<HistoryProject> = projects(ConversationScope.ALL)
    suspend fun createProject(body: ProjectCreate): HistoryProject
    suspend fun updateProject(id: String, body: ProjectPatch): HistoryProject
    suspend fun deleteProject(id: String)
    /** «Rendi progetto» (SPEC §98): convert a folder to a work project. */
    suspend fun convertProject(id: String, body: io.github.enricof64.eri.shared.history.ConvertRequest): io.github.enricof64.eri.shared.history.ConvertResult =
        throw UnsupportedOperationException("convert")
    /** «Unisci a un progetto» (SPEC §98.X): merge a folder into an existing work project. */
    suspend fun mergeProject(id: String, body: io.github.enricof64.eri.shared.history.MergeRequest): io.github.enricof64.eri.shared.history.MergeResult =
        throw UnsupportedOperationException("merge")

    suspend fun conversations(query: ConversationQuery): ConversationListPage
    /** SPEC §16.10: tell the server the person looked at [id] as of [ts]; a source without a server does nothing. */
    suspend fun markSeen(id: String, ts: Double) {}
    suspend fun categories(scope: ConversationScope, archived: Boolean): CategoryCounts?
    suspend fun conversation(id: String, beforeSeq: Int? = null, limit: Int = PAGE_SIZE): ConversationPage
    suspend fun messages(id: String, beforeSeq: Int?, limit: Int = PAGE_SIZE): MessagePage
    suspend fun createConversation(body: ConversationCreate): HistoryConversation
    suspend fun patchConversation(id: String, patch: ConversationPatch): HistoryConversation
    suspend fun deleteConversation(id: String)
    suspend fun regenerate(id: String, model: String?, thinking: Boolean? = null, reasoningLevel: String? = null): RegenerateResponse
    suspend fun switchBranch(id: String, messageId: String): ConversationPage
    suspend fun promote(id: String, body: PromoteRequest): PromoteResponse
    suspend fun exportMarkdown(id: String): String
    /** Last turn of the conversation (SPEC §16.8): `streaming` = still running on the server. */
    suspend fun turnState(id: String): TurnStatus
    /** Stores turns answered on the phone while offline (SPEC §16.9); idempotent on their client ids. */
    suspend fun appendOfflineTurns(id: String, body: OfflineTurnsRequest): OfflineTurnsResponse
    /** Pending approval cards of the conversation (SPEC §47.2), for a chat opened without a socket. */
    suspend fun pendingApprovals(id: String): List<io.github.enricof64.eri.shared.model.ApprovalCard> = emptyList()
    /** «Non va» (SPEC §152): the report on an answer and its diagnosis. */
    suspend fun feedback(id: String, messageId: String): io.github.enricof64.eri.shared.history.ChatFeedback? =
        throw UnsupportedOperationException("feedback")
    suspend fun sendFeedback(id: String, messageId: String, note: String): io.github.enricof64.eri.shared.history.ChatFeedback? =
        throw UnsupportedOperationException("feedback")
    /** SPEC §313: the absolute signed URL that opens stored attachment [id] (5 min); never log or keep it. */
    suspend fun attachmentUrl(id: String): String =
        throw UnsupportedOperationException("attachments")
    /** SPEC §313: the bytes of a stored attachment (thumb or original), authenticated. */
    suspend fun attachmentBytes(id: String, thumb: Boolean): ByteArray =
        throw UnsupportedOperationException("attachments")
    /** SPEC §915: the chat board's task (its snapshot), and the three controls of its card. */
    suspend fun boardTask(id: String): io.github.enricof64.eri.shared.history.BoardTask =
        throw UnsupportedOperationException("board")
    suspend fun stopBoard(id: String): io.github.enricof64.eri.shared.history.BoardTask =
        throw UnsupportedOperationException("board")
    suspend fun startBoard(id: String): io.github.enricof64.eri.shared.history.BoardTask =
        throw UnsupportedOperationException("board")
    suspend fun stopBoardCard(id: String, cardId: String): io.github.enricof64.eri.shared.history.BoardTask =
        throw UnsupportedOperationException("board")
    /** «Annulla» on a timer card (SPEC §33): `POST /v1/timers/{id}/{action}`. */
    suspend fun timerAction(id: String, action: String): io.github.enricof64.eri.shared.history.ChatTimer =
        throw UnsupportedOperationException("timers")
    /** The phone's Clock timer after the turn (SPEC §33.4): `POST /v1/timers/{id}/phone`. */
    suspend fun timerPhone(id: String, state: String): io.github.enricof64.eri.shared.history.ChatTimer =
        throw UnsupportedOperationException("timers")
    /** «Secondo parere» (SPEC §193.2): `POST /v1/history/conversations/{id}/second-opinion`. */
    suspend fun secondOpinion(id: String, model: String, question: String = ""): io.github.enricof64.eri.shared.history.SecondOpinionResult =
        throw UnsupportedOperationException("second-opinion")
    /** «Condensa ora» (SPEC §34.2): `POST /v1/history/conversations/{id}/condense`. */
    suspend fun condense(id: String): io.github.enricof64.eri.shared.history.CondenseResult =
        throw UnsupportedOperationException("condense")
    /** A cited Brain document (SPEC §37.1): `GET /v1/app/document?doc_id=&user_id=`. */
    suspend fun document(docId: String, userId: String?): io.github.enricof64.eri.shared.history.BrainDocument =
        throw UnsupportedOperationException("documents")
    /** SPEC §156: the original PDF of a cited document (`file_url` of [document]). */
    suspend fun documentFile(fileUrl: String): ByteArray = throw UnsupportedOperationException("documents")
    /** The user's chat preferences (SPEC §37.3): `GET /v1/app/chat/prefs`. */
    suspend fun chatPrefs(): io.github.enricof64.eri.shared.history.ChatPrefs =
        throw UnsupportedOperationException("chat prefs")
    /** `PUT /v1/app/chat/prefs`: the stored preferences come back. */
    suspend fun setChatPrefs(prefs: io.github.enricof64.eri.shared.history.ChatPrefs): io.github.enricof64.eri.shared.history.ChatPrefs =
        throw UnsupportedOperationException("chat prefs")

    /** The trash (SPEC §74): `GET /v1/history/trash`. */
    suspend fun trash(): io.github.enricof64.eri.shared.history.ChatTrashPage = throw UnsupportedOperationException("trash")
    suspend fun restoreFromTrash(id: String): HistoryConversation = throw UnsupportedOperationException("trash")
    suspend fun purgeFromTrash(id: String): Unit = throw UnsupportedOperationException("trash")
    suspend fun emptyTrash(): Unit = throw UnsupportedOperationException("trash")

    companion object {
        const val PAGE_SIZE = 40
    }
}

/** The real one: the history API of the ACTIVE profile (a profile switch changes server and token). */
open class ApiHistorySource(private val repository: BrainRepository) : HistorySource {
    private suspend fun api() = repository.history()

    /** Runs a call that acts on conversation [id]; a host that enters a chat's work space around it overrides this (iOS, SPEC §404). */
    protected open suspend fun <T> acting(id: String, block: suspend () -> T): T = block()

    override suspend fun projects(scope: ConversationScope) = api().projects(archived = false, scope = scope)
    override suspend fun projectsEverywhere() = api().projectsEverywhere()
    override suspend fun createProject(body: ProjectCreate) = api().createProject(body)
    override suspend fun updateProject(id: String, body: ProjectPatch) = api().updateProject(id, body)
    override suspend fun deleteProject(id: String) = api().deleteProject(id, deleteConversations = false)
    override suspend fun convertProject(id: String, body: io.github.enricof64.eri.shared.history.ConvertRequest) = api().convertProject(id, body)
    override suspend fun mergeProject(id: String, body: io.github.enricof64.eri.shared.history.MergeRequest) = api().mergeProject(id, body)

    override suspend fun conversations(query: ConversationQuery) = api().conversations(query)
    override suspend fun categories(scope: ConversationScope, archived: Boolean) = api().categories(scope, archived)
    override suspend fun conversation(id: String, beforeSeq: Int?, limit: Int) = api().conversation(id, beforeSeq, limit)
    override suspend fun messages(id: String, beforeSeq: Int?, limit: Int) = api().messages(id, beforeSeq, limit)
    override suspend fun createConversation(body: ConversationCreate) = api().createConversation(body)
    override suspend fun patchConversation(id: String, patch: ConversationPatch) = acting(id) { api().patchConversation(id, patch) }
    override suspend fun markSeen(id: String, ts: Double) { acting(id) { api().markSeen(id, ts) } }
    override suspend fun deleteConversation(id: String) = acting(id) { api().deleteConversation(id) }
    override suspend fun trash() = api().trash()
    override suspend fun restoreFromTrash(id: String) = api().restoreFromTrash(id)
    override suspend fun purgeFromTrash(id: String) = api().purgeFromTrash(id)
    override suspend fun emptyTrash() = api().emptyTrash()
    override suspend fun regenerate(id: String, model: String?, thinking: Boolean?, reasoningLevel: String?) = api().regenerate(id, model, thinking, reasoningLevel)
    override suspend fun switchBranch(id: String, messageId: String) = api().switchBranch(id, messageId)
    override suspend fun promote(id: String, body: PromoteRequest) = api().promote(id, body)
    override suspend fun exportMarkdown(id: String) = api().exportMarkdown(id)
    override suspend fun turnState(id: String) = api().turnState(id)
    override suspend fun pendingApprovals(id: String) = api().pendingApprovals(id)
    override suspend fun appendOfflineTurns(id: String, body: OfflineTurnsRequest) = api().appendOfflineTurns(id, body)
    override suspend fun timerAction(id: String, action: String) = api().timerAction(id, action)
    override suspend fun boardTask(id: String) = api().boardTask(id)
    override suspend fun stopBoard(id: String) = api().boardAction(id, "cancel")
    override suspend fun startBoard(id: String) = api().boardAction(id, "board/start")
    override suspend fun stopBoardCard(id: String, cardId: String) = api().boardAction(id, "board/cards/$cardId/stop")
    override suspend fun feedback(id: String, messageId: String) = api().feedback(id, messageId).feedback
    override suspend fun sendFeedback(id: String, messageId: String, note: String) = api().sendFeedback(id, messageId, note).feedback
    override suspend fun attachmentBytes(id: String, thumb: Boolean) = api().attachmentBytes(id, thumb)
    override suspend fun attachmentUrl(id: String): String { val a = api(); return a.baseUrl + a.attachmentLink(id).url }
    override suspend fun timerPhone(id: String, state: String) = api().timerPhone(id, state)
    override suspend fun condense(id: String) = api().condense(id)
    override suspend fun secondOpinion(id: String, model: String, question: String) = api().secondOpinion(id, model, question)
    override suspend fun document(docId: String, userId: String?) = api().document(docId, userId)
    override suspend fun documentFile(fileUrl: String) = api().documentFile(fileUrl)
    override suspend fun chatPrefs() = api().chatPrefs()
    override suspend fun setChatPrefs(prefs: io.github.enricof64.eri.shared.history.ChatPrefs) = api().setChatPrefs(prefs)
}
