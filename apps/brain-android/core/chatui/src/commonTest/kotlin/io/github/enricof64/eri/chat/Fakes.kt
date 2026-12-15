// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.data.HistorySource
import io.github.enricof64.eri.shared.history.CategoryCounts
import io.github.enricof64.eri.shared.history.ConversationCreate
import io.github.enricof64.eri.shared.history.ConversationListPage
import io.github.enricof64.eri.shared.history.ConversationPage
import io.github.enricof64.eri.shared.history.ConversationPatch
import io.github.enricof64.eri.shared.history.ConvertRequest
import io.github.enricof64.eri.shared.history.ConvertResult
import io.github.enricof64.eri.shared.history.MergeRequest
import io.github.enricof64.eri.shared.history.MergeResult
import io.github.enricof64.eri.shared.history.ConversationScope
import io.github.enricof64.eri.shared.history.HistoryConversation
import io.github.enricof64.eri.shared.history.HistoryMessage
import io.github.enricof64.eri.shared.history.HistoryProject
import io.github.enricof64.eri.shared.history.MessagePage
import io.github.enricof64.eri.shared.history.MessageSiblings
import io.github.enricof64.eri.shared.history.ProjectCreate
import io.github.enricof64.eri.shared.history.ProjectPatch
import io.github.enricof64.eri.shared.history.ProjectTarget
import io.github.enricof64.eri.shared.history.PromoteRequest
import io.github.enricof64.eri.shared.history.PromoteResponse
import io.github.enricof64.eri.shared.history.RegenerateResponse
import io.github.enricof64.eri.shared.history.TurnStatus
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.model.ServerMessage
import io.github.enricof64.eri.shared.net.AssistFrame
import io.github.enricof64.eri.shared.net.AssistTransport
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.net.ConversationQuery
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.receiveAsFlow

// Test doubles: fictional data only (Alice, Bob, "family" is a generic shared account).

fun conv(
    id: String,
    updatedAt: Double = 100.0,
    channel: String = "chat",
    category: String? = null,
    pinned: Boolean = false,
    archived: Boolean = false,
    projectId: String? = null,
    shared: Boolean = false,
    readOnly: Boolean = false,
    title: String = "Conversation $id",
    agentId: String? = null,
) = HistoryConversation(
    id = id, title = title, channel = channel, category = category, pinned = pinned, archived = archived,
    projectId = projectId, shared = shared, readOnly = readOnly, updatedAt = updatedAt, createdAt = updatedAt, agentId = agentId,
)

fun msg(id: String, role: String, content: String, parent: String? = null, seq: Int = 0, siblings: MessageSiblings? = null) =
    HistoryMessage(id = id, parentId = parent, seq = seq, role = role, content = content, siblings = siblings)

/** An in-memory history server with the rules the view models rely on. */
class FakeHistory : HistorySource {
    val conversations = linkedMapOf<String, HistoryConversation>()
    val pages = mutableMapOf<String, List<HistoryMessage>>()
    val queries = mutableListOf<ConversationQuery>()
    val created = mutableListOf<ConversationCreate>()
    val patches = mutableListOf<Pair<String, ConversationPatch>>()
    val branchSwitches = mutableListOf<Pair<String, String>>()
    val regenerations = mutableListOf<Pair<String, String?>>()
    val olderRequests = mutableListOf<Int?>()
    val converts = mutableListOf<Pair<String, ConvertRequest>>()
    val merges = mutableListOf<Pair<String, MergeRequest>>()
    var counts: CategoryCounts? = null
    var offline = false
    /** Server before §16.5: ignores category/scope filters. */
    var legacy = false
    var pageSize = 2
    var convertResult: ConvertResult? = null
    var mergeResult: MergeResult? = null
    private var next = 0

    private fun net() { if (offline) throw BrainApiException(0, "network", "offline") }

    override suspend fun projects(scope: ConversationScope): List<HistoryProject> { net(); return listOf(HistoryProject("p1", "Garden")) }
    override suspend fun createProject(body: ProjectCreate) = HistoryProject("p-new", body.name, owner = body.owner, shared = body.owner != null)
    override suspend fun updateProject(id: String, body: ProjectPatch) = HistoryProject(id, body.name ?: "")
    override suspend fun deleteProject(id: String) = Unit
    override suspend fun convertProject(id: String, body: ConvertRequest): ConvertResult {
        net()
        converts += id to body
        return convertResult ?: ConvertResult(dryRun = body.dryRun, createsProject = false, counts = mapOf("chats" to 3), blockers = emptyMap(), planId = "plan-1")
    }

    override suspend fun mergeProject(id: String, body: MergeRequest): MergeResult {
        net()
        merges += id to body
        return mergeResult ?: MergeResult(dryRun = body.dryRun, counts = mapOf("chats" to 2), blockers = emptyMap(), planId = "plan-merge-1")
    }

    override suspend fun conversations(query: ConversationQuery): ConversationListPage {
        net()
        queries += query
        var rows = conversations.values.sortedByDescending { it.updatedAt }
            .filter { it.archived == query.archived }
            .filter { query.pinned == null || it.pinned == query.pinned }
            .filter { query.projectId == null || it.projectId == query.projectId }
        if (!legacy && query.categories.isNotEmpty()) rows = rows.filter { it.effectiveCategory in query.categories }
        if (!legacy && query.agents.isNotEmpty()) rows = rows.filter { io.github.enricof64.eri.shared.history.AgentFilter.matches(it, query.agents) }
        query.before?.let { b -> rows = rows.filter { it.updatedAt < b } }
        val page = rows.take(query.limit.coerceAtMost(pageSize))
        val more = rows.size > page.size
        return ConversationListPage(page, if (more) page.last().updatedAt else null)
    }

    override suspend fun categories(scope: ConversationScope, archived: Boolean) = counts

    override suspend fun conversation(id: String, beforeSeq: Int?, limit: Int): ConversationPage {
        net()
        val c = conversations[id] ?: throw BrainApiException(404, "history.not_found", "nope")
        val all = pages[id].orEmpty()
        val page = all.takeLast(limit)
        return ConversationPage(c, page, hasMore = all.size > page.size, nextBeforeSeq = if (all.size > page.size) page.first().seq else null)
    }

    override suspend fun messages(id: String, beforeSeq: Int?, limit: Int): MessagePage {
        net()
        olderRequests += beforeSeq
        val older = pages[id].orEmpty().filter { beforeSeq == null || it.seq < beforeSeq }
        val page = older.takeLast(limit)
        return MessagePage(page, hasMore = older.size > page.size, nextBeforeSeq = if (older.size > page.size) page.first().seq else null)
    }

    override suspend fun createConversation(body: ConversationCreate): HistoryConversation {
        net()
        created += body
        val c = conv("c-new-${next++}", updatedAt = 1000.0 + next, projectId = body.projectId, title = "")
            .copy(agentId = body.agentId, knowledgeFolders = body.knowledgeFolders.orEmpty())
        conversations[c.id] = c
        return c
    }

    /** SPEC §16.10: the seen marks the server received (and the status it answers with when [seenStatus] is set). */
    val seenPosts = mutableListOf<Pair<String, Double>>()
    var seenStatus: Int? = null

    override suspend fun markSeen(id: String, ts: Double) {
        net()
        seenStatus?.let { throw BrainApiException(it, "x", "refused") }
        seenPosts += id to ts
    }

    override suspend fun patchConversation(id: String, patch: ConversationPatch): HistoryConversation {
        net()
        patches += id to patch
        var c = conversations.getValue(id)
        patch.title?.let { c = c.copy(title = it) }
        patch.pinned?.let { c = c.copy(pinned = it) }
        patch.archived?.let { c = c.copy(archived = it) }
        when (val t = patch.project) {
            ProjectTarget.None -> c = c.copy(projectId = null)
            is ProjectTarget.Into -> c = c.copy(projectId = t.projectId)
            null -> Unit
        }
        when (val a = patch.agent) {
            io.github.enricof64.eri.shared.history.AgentTarget.None -> c = c.copy(agentId = null)
            is io.github.enricof64.eri.shared.history.AgentTarget.Use -> c = c.copy(agentId = a.agentId)
            null -> Unit
        }
        patch.knowledgeFolders?.let { c = c.copy(knowledgeFolders = it) }
        conversations[id] = c
        return c
    }

    /** SPEC §74: a delete moves the chat to the trash. */
    val trashed = linkedMapOf<String, HistoryConversation>()

    override suspend fun deleteConversation(id: String) { net(); conversations.remove(id)?.let { trashed[id] = it } }

    override suspend fun trash() = io.github.enricof64.eri.shared.history.ChatTrashPage(30, trashed.values.map {
        io.github.enricof64.eri.shared.history.TrashedConversation(it.id, it.title, deletedAt = 100.0, purgeAfter = 100.0 + 30 * 86400)
    })

    override suspend fun restoreFromTrash(id: String): HistoryConversation {
        net(); val c = trashed.remove(id) ?: throw io.github.enricof64.eri.shared.net.BrainApiException(404, "history.not_found", "not in the trash")
        conversations[id] = c; return c
    }

    override suspend fun purgeFromTrash(id: String) { net(); trashed.remove(id) }

    override suspend fun emptyTrash() { net(); trashed.clear() }

    override suspend fun regenerate(id: String, model: String?, thinking: Boolean?, reasoningLevel: String?): RegenerateResponse {
        net(); regenerations += id to model; return RegenerateResponse()
    }

    override suspend fun switchBranch(id: String, messageId: String): ConversationPage {
        net(); branchSwitches += id to messageId; return conversation(id, null, 40)
    }

    override suspend fun promote(id: String, body: PromoteRequest): PromoteResponse {
        val c = conv("c-promoted", updatedAt = 5000.0)
        conversations[c.id] = c
        return PromoteResponse(c)
    }

    override suspend fun exportMarkdown(id: String) = "# ${conversations[id]?.title}"

    /** Last turn per conversation (SPEC §16.8); absent = `none`. */
    val turnStates = mutableMapOf<String, TurnStatus>()
    var turnStateCalls = 0
    override suspend fun turnState(id: String): TurnStatus { net(); turnStateCalls++; return turnStates[id] ?: TurnStatus(conversationId = id) }

    /** `GET …/approvals` (SPEC §47.2): the pending cards of each conversation, and how often asked. */
    val pendingCards = mutableMapOf<String, List<io.github.enricof64.eri.shared.model.ApprovalCard>>()
    val pendingAsked = mutableListOf<String>()
    override suspend fun pendingApprovals(id: String): List<io.github.enricof64.eri.shared.model.ApprovalCard> {
        net(); pendingAsked += id; return pendingCards[id].orEmpty()
    }

    /** «Annulla» and the other timer actions (SPEC §33). */
    val timerActions = mutableListOf<Pair<String, String>>()
    override suspend fun timerAction(id: String, action: String): io.github.enricof64.eri.shared.history.ChatTimer {
        net()
        timerActions += id to action
        return io.github.enricof64.eri.shared.history.ChatTimer(id = id, label = "Pasta", state = if (action == "cancel") "cancelled" else "running", phone = true)
    }

    /** SPEC §915: the chat board's task by id (null = gone, 404), and the controls called on it. */
    val boardTasks = mutableMapOf<String, io.github.enricof64.eri.shared.history.BoardTask>()
    val boardReads = mutableListOf<String>()
    val boardCalls = mutableListOf<String>()
    override suspend fun boardTask(id: String): io.github.enricof64.eri.shared.history.BoardTask {
        net(); boardReads += id
        return boardTasks[id] ?: throw BrainApiException(404, "bg.not_found", "task not found")
    }
    override suspend fun stopBoard(id: String): io.github.enricof64.eri.shared.history.BoardTask { net(); boardCalls += "stop:$id"; return boardTasks.getValue(id) }
    override suspend fun startBoard(id: String): io.github.enricof64.eri.shared.history.BoardTask { net(); boardCalls += "start:$id"; return boardTasks.getValue(id) }
    override suspend fun stopBoardCard(id: String, cardId: String): io.github.enricof64.eri.shared.history.BoardTask {
        net(); boardCalls += "card:$id:$cardId"; return boardTasks.getValue(id)
    }

    /** `POST /v1/timers/{id}/phone` (SPEC §33.4): the calls, and the server's answer (throw = refused). */
    val timerPhoneCalls = mutableListOf<Pair<String, String>>()
    var timerPhoneAnswer: (String, String) -> io.github.enricof64.eri.shared.history.ChatTimer = { id, state ->
        io.github.enricof64.eri.shared.history.ChatTimer(id = id, label = "Pasta", state = "running", endsAt = 1300.0,
            serverNow = 1000.0, phone = state == "set", phoneState = state)
    }
    override suspend fun timerPhone(id: String, state: String): io.github.enricof64.eri.shared.history.ChatTimer {
        net()
        timerPhoneCalls += id to state
        return timerPhoneAnswer(id, state)
    }

    /** Chat preferences (SPEC §37.3) as the server stores them; null = an older server (404). */
    var prefs: io.github.enricof64.eri.shared.history.ChatPrefs? = io.github.enricof64.eri.shared.history.ChatPrefs()
    val prefsPuts = mutableListOf<Boolean>()
    override suspend fun chatPrefs(): io.github.enricof64.eri.shared.history.ChatPrefs {
        net()
        return prefs ?: throw BrainApiException(404, "http_404", "Not Found")
    }
    override suspend fun setChatPrefs(prefs: io.github.enricof64.eri.shared.history.ChatPrefs): io.github.enricof64.eri.shared.history.ChatPrefs {
        net()
        prefsPuts += prefs.showThinking
        if (this.prefs == null) throw BrainApiException(404, "http_404", "Not Found")
        this.prefs = prefs
        return prefs
    }

    /** Brain documents of the citations (SPEC §37.1) by doc id; absent = 404. */
    val documents = mutableMapOf<String, io.github.enricof64.eri.shared.history.BrainDocument>()
    val documentCalls = mutableListOf<Pair<String, String?>>()
    override suspend fun document(docId: String, userId: String?): io.github.enricof64.eri.shared.history.BrainDocument {
        net()
        documentCalls += docId to userId
        return documents[docId] ?: throw BrainApiException(404, "brain.not_found", "not found")
    }

    /** Original PDFs by `file_url` (SPEC §156); absent = 404. */
    val files = mutableMapOf<String, ByteArray>()
    val fileCalls = mutableListOf<String>()
    override suspend fun documentFile(fileUrl: String): ByteArray {
        net()
        fileCalls += fileUrl
        return files[fileUrl] ?: throw BrainApiException(404, "brain.not_found", "not found")
    }

    /** Offline turns stored per conversation (SPEC §16.9), idempotent on client ids like the server. */
    val offlineAppends = mutableListOf<Pair<String, List<String>>>()
    override suspend fun appendOfflineTurns(id: String, body: io.github.enricof64.eri.shared.history.OfflineTurnsRequest):
        io.github.enricof64.eri.shared.history.OfflineTurnsResponse {
        net()
        val c = conversations[id] ?: throw BrainApiException(404, "history.not_found", "nope")
        val have = pages[id].orEmpty()
        val known = have.filter { it.offline }.map { it.id }.toSet()
        val fresh = body.messages.filter { it.clientId !in known }
        var seq = (have.maxOfOrNull { it.seq } ?: 0)
        pages[id] = have + fresh.map { m -> HistoryMessage(id = m.clientId, seq = ++seq, role = m.role, content = m.content, offline = true) }
        offlineAppends += id to body.messages.map { it.clientId }
        return io.github.enricof64.eri.shared.history.OfflineTurnsResponse(c, added = fresh.size, skipped = body.messages.size - fresh.size)
    }
}

/** A WebSocket that records what the app sends and answers each `text` like the server. */
class FakeSocket(private val reply: String = "Hello Alice") : AssistTransport {
    val sent = mutableListOf<ClientMessage>()
    private val inbox = Channel<AssistFrame>(Channel.UNLIMITED)
    override val incoming: Flow<AssistFrame> = inbox.receiveAsFlow()
    var autoAnswer = true
    var onText: ((ClientMessage.Text) -> Unit)? = null
    var onAttach: ((ClientMessage.Attach) -> Unit)? = null

    fun emit(m: ServerMessage) { inbox.trySend(AssistFrame.Message(m)) }

    override suspend fun send(message: ClientMessage) {
        sent += message
        if (message is ClientMessage.Hello) emit(ServerMessage.Ready("s1", conversationId = message.conversationId))
        if (message is ClientMessage.Text) {
            onText?.invoke(message)
            if (autoAnswer) {
                emit(ServerMessage.TextDelta(message.turnId, reply.take(5)))
                emit(ServerMessage.TextDelta(message.turnId, reply.drop(5)))
                emit(ServerMessage.TextDone(message.turnId, reply))
                emit(ServerMessage.Done(message.turnId, conversationId = message.conversationId, messageId = "m-answer"))
            }
        }
        if (message is ClientMessage.Attach) onAttach?.invoke(message)
        if (message is ClientMessage.Cancel) emit(ServerMessage.Done(message.turnId, cancelled = true))
    }

    override suspend fun sendAudio(pcm: ByteArray) = Unit
    override suspend fun close() { inbox.close() }
}
