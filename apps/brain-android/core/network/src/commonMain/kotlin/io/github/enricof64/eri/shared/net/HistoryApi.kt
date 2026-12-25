// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared.net

import io.github.enricof64.eri.shared.history.ArtifactContent
import io.github.enricof64.eri.shared.history.AgentTarget
import io.github.enricof64.eri.shared.history.ArtifactList
import io.github.enricof64.eri.shared.history.ArtifactPage
import io.github.enricof64.eri.shared.history.BranchRequest
import io.github.enricof64.eri.shared.history.CategoryCounts
import io.github.enricof64.eri.shared.history.ChatCategory
import io.github.enricof64.eri.shared.history.ConvertRequest
import io.github.enricof64.eri.shared.history.ConvertResult
import io.github.enricof64.eri.shared.history.MergeRequest
import io.github.enricof64.eri.shared.history.MergeResult
import io.github.enricof64.eri.shared.history.ConversationCreate
import io.github.enricof64.eri.shared.history.ConversationListPage
import io.github.enricof64.eri.shared.history.ConversationPage
import io.github.enricof64.eri.shared.history.ConversationPatch
import io.github.enricof64.eri.shared.history.ConversationScope
import io.github.enricof64.eri.shared.history.HistoryConversation
import io.github.enricof64.eri.shared.history.HistoryInfo
import io.github.enricof64.eri.shared.history.HistoryProject
import io.github.enricof64.eri.shared.history.HistoryProjectList
import io.github.enricof64.eri.shared.history.MessagePage
import io.github.enricof64.eri.shared.history.OfflineTurnsRequest
import io.github.enricof64.eri.shared.history.OfflineTurnsResponse
import io.github.enricof64.eri.shared.history.ProjectCreate
import io.github.enricof64.eri.shared.history.ProjectPatch
import io.github.enricof64.eri.shared.history.ProjectTarget
import io.github.enricof64.eri.shared.history.PromoteRequest
import io.github.enricof64.eri.shared.history.PromoteResponse
import io.github.enricof64.eri.shared.history.RegenerateRequest
import io.github.enricof64.eri.shared.history.RegenerateResponse
import io.github.enricof64.eri.shared.history.TurnStatus
import io.github.enricof64.eri.shared.model.ApiErrorBody
import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.shared.history.KnowledgeFolder
import io.ktor.client.HttpClient
import io.ktor.client.request.HttpRequestBuilder
import io.ktor.client.request.bearerAuth
import io.ktor.client.request.delete
import io.ktor.client.request.get
import io.ktor.client.request.parameter
import io.ktor.client.request.patch
import io.ktor.client.request.post
import io.ktor.client.request.put
import io.ktor.client.request.setBody
import io.ktor.client.statement.HttpResponse
import io.ktor.client.statement.bodyAsBytes
import io.ktor.client.statement.bodyAsText
import io.ktor.http.ContentType
import io.ktor.http.contentType
import io.ktor.http.encodeURLPathPart
import io.ktor.http.isSuccess
import kotlinx.coroutines.CancellationException
import kotlinx.serialization.KSerializer
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject

/** Filters of `GET /v1/history/conversations` (SPEC §16.3). */
data class ConversationQuery(
    /** null = every project; with [unfiledOnly] = only conversations without a project. */
    val projectId: String? = null,
    val unfiledOnly: Boolean = false,
    val pinned: Boolean? = null,
    val archived: Boolean = false,
    /** Empty = all categories. */
    val categories: Set<ChatCategory> = emptySet(),
    val scope: ConversationScope = ConversationScope.ALL,
    val q: String? = null,
    /** Paging cursor: `next_before` of the previous page. */
    val before: Double? = null,
    val limit: Int = 30,
    /**
     * SPEC §78: the person's chats of EVERY space (`/v1/history/spaces/conversations`,
     * no space header). [space] narrows it: `personal` or a work space id.
     */
    val everywhere: Boolean = false,
    val space: String? = null,
    /**
     * SPEC §78.4: the «Voce» filter — the [ChatCategory.ASSISTANT] category is
     * sent as `voice` (quick requests plus every chat with a spoken turn).
     */
    val voice: Boolean = false,
    /**
     * SPEC §432: only the chats held with these agents (`agent`, comma-separated); [io.github.enricof64.eri.shared.history.AgentFilter.ASSISTANT]
     * is the assistant itself. Empty = every chat. A server before §432 ignores it (the app then filters the rows itself).
     */
    val agents: Set<String> = emptySet(),
) {
    /** The `category` parameter. */
    fun categoryParam(): String = categories.joinToString(",") { if (voice && it == ChatCategory.ASSISTANT) "voice" else it.wire }
}

/**
 * Client of the conversation history (`/v1/history`, SPEC §16) for ONE profile.
 * Same host, token and error handling ([BrainApiException]) as [BrainApi].
 */
class HistoryApi(
    serverUrl: String,
    private val token: String,
    private val http: HttpClient,
) {
    val baseUrl: String = normalizeServerUrl(serverUrl)

    suspend fun info(): HistoryInfo = getJson("/v1/history", HistoryInfo.serializer())

    // ── projects ────────────────────────────────────────────────────────────
    suspend fun projects(archived: Boolean? = false, scope: ConversationScope = ConversationScope.ALL): List<HistoryProject> =
        getJson("/v1/history/projects", HistoryProjectList.serializer()) {
            archived?.let { parameter("archived", it) }
            parameter("scope", scope.wire)
        }.results

    /** Chats of every space the person is in (SPEC §78); only the list's filters apply. */
    private suspend fun everywhere(query: ConversationQuery): ConversationListPage =
        getJson("/v1/history/spaces/conversations", ConversationListPage.serializer()) {
            query.space?.let { parameter("space", it) }
            query.pinned?.let { parameter("pinned", it) }
            parameter("archived", query.archived)
            if (query.categories.isNotEmpty()) parameter("category", query.categoryParam())
            io.github.enricof64.eri.shared.history.AgentFilter.param(query.agents)?.let { parameter("agent", it) }
            query.before?.let { parameter("before", it) }
            parameter("limit", query.limit)
        }

    /** Chat folders of every space (SPEC §78): personal first, then each work space's (with `space`). */
    suspend fun projectsEverywhere(): List<HistoryProject> =
        getJson("/v1/history/spaces/projects", HistoryProjectList.serializer()) {}.results

    suspend fun createProject(body: ProjectCreate): HistoryProject =
        send("/v1/history/projects", Verb.POST, BrainJson.encodeToString(ProjectCreate.serializer(), body), HistoryProject.serializer())

    suspend fun updateProject(id: String, body: ProjectPatch): HistoryProject =
        send("/v1/history/projects/${seg(id)}", Verb.PATCH, BrainJson.encodeToString(ProjectPatch.serializer(), body), HistoryProject.serializer())

    suspend fun deleteProject(id: String, deleteConversations: Boolean = false) {
        call { http.delete("$baseUrl/v1/history/projects/${seg(id)}") { auth(); parameter("delete_conversations", deleteConversations) } }
    }

    suspend fun convertProject(id: String, body: ConvertRequest): ConvertResult =
        send("/v1/history/projects/${seg(id)}/convert", Verb.POST, BrainJson.encodeToString(ConvertRequest.serializer(), body), ConvertResult.serializer())

    suspend fun mergeProject(id: String, body: MergeRequest): MergeResult =
        send("/v1/history/projects/${seg(id)}/merge", Verb.POST, BrainJson.encodeToString(MergeRequest.serializer(), body), MergeResult.serializer())

    // ── conversations ───────────────────────────────────────────────────────
    suspend fun conversations(query: ConversationQuery): ConversationListPage =
        if (query.everywhere) everywhere(query) else getJson("/v1/history/conversations", ConversationListPage.serializer()) {
            when {
                query.unfiledOnly -> parameter("project_id", "none")
                query.projectId != null -> parameter("project_id", query.projectId)
            }
            query.pinned?.let { parameter("pinned", it) }
            parameter("archived", query.archived)
            if (query.categories.isNotEmpty()) parameter("category", query.categoryParam())
            parameter("scope", query.scope.wire)
            io.github.enricof64.eri.shared.history.AgentFilter.param(query.agents)?.let { parameter("agent", it) }
            query.q?.trim()?.takeIf { it.isNotEmpty() }?.let { parameter("q", it) }
            query.before?.let { parameter("before", it) }
            parameter("limit", query.limit)
        }

    /** Counts per category for the tabs; null when the server predates categories (404). */
    suspend fun categories(scope: ConversationScope = ConversationScope.ALL, archived: Boolean = false): CategoryCounts? = try {
        getJson("/v1/history/categories", CategoryCounts.serializer()) {
            parameter("scope", scope.wire)
            parameter("archived", archived)
        }
    } catch (e: BrainApiException) {
        if (e.status == 404 || e.status == 405) null else throw e
    }

    suspend fun createConversation(body: ConversationCreate): HistoryConversation =
        send("/v1/history/conversations", Verb.POST, BrainJson.encodeToString(ConversationCreate.serializer(), body), HistoryConversation.serializer())

    suspend fun conversation(id: String, beforeSeq: Int? = null, limit: Int = 40): ConversationPage =
        getJson("/v1/history/conversations/${seg(id)}", ConversationPage.serializer()) {
            beforeSeq?.let { parameter("before_seq", it) }
            parameter("limit", limit)
        }

    /** Turns answered on the phone while offline, stored as they are (SPEC §16.9). */
    suspend fun appendOfflineTurns(id: String, body: OfflineTurnsRequest): OfflineTurnsResponse =
        send("/v1/history/conversations/${seg(id)}/offline-turns", Verb.POST,
            BrainJson.encodeToString(OfflineTurnsRequest.serializer(), body), OfflineTurnsResponse.serializer())

    /** Last turn of the conversation (SPEC §16.8); `none` from a server that predates it (404). */
    /**
     * The pending approval cards of a conversation (SPEC §47.2): what the
     * socket replays, for a chat opened without one. An older server (404/405)
     * has none to give.
     */
    suspend fun pendingApprovals(id: String): List<io.github.enricof64.eri.shared.model.ApprovalCard> = try {
        getJson("/v1/history/conversations/${seg(id)}/approvals",
            io.github.enricof64.eri.shared.model.ApprovalCardList.serializer()).results
    } catch (e: BrainApiException) {
        if (e.status == 404 || e.status == 405) emptyList() else throw e
    }

    suspend fun turnState(id: String): TurnStatus = try {
        getJson("/v1/history/conversations/${seg(id)}/turn", TurnStatus.serializer())
    } catch (e: BrainApiException) {
        if (e.status == 404 || e.status == 405) TurnStatus(conversationId = id) else throw e
    }

    suspend fun messages(id: String, beforeSeq: Int? = null, limit: Int = 40): MessagePage =
        getJson("/v1/history/conversations/${seg(id)}/messages", MessagePage.serializer()) {
            beforeSeq?.let { parameter("before_seq", it) }
            parameter("limit", limit)
        }

    suspend fun patchConversation(id: String, patch: ConversationPatch): HistoryConversation =
        send("/v1/history/conversations/${seg(id)}", Verb.PATCH, patchBody(patch).toString(), HistoryConversation.serializer())

    /** SPEC §16.10: moves the person's seen cursor of [id] forward to [ts] (epoch seconds); idempotent, never back. */
    suspend fun markSeen(id: String, ts: Double): Double =
        send("/v1/history/conversations/${seg(id)}/seen", Verb.POST, """{"ts":$ts}""", io.github.enricof64.eri.shared.history.SeenAck.serializer()).seenAt

    suspend fun deleteConversation(id: String) {
        call { http.delete("$baseUrl/v1/history/conversations/${seg(id)}") { auth() } }
    }

    // ── the trash (SPEC §74): a delete moves a chat there for 30 days ────────
    suspend fun trash(): io.github.enricof64.eri.shared.history.ChatTrashPage =
        getJson("/v1/history/trash", io.github.enricof64.eri.shared.history.ChatTrashPage.serializer())

    suspend fun restoreFromTrash(id: String): HistoryConversation =
        send("/v1/history/trash/${seg(id)}/restore", Verb.POST, "{}", HistoryConversation.serializer())

    /** Delete forever (messages, attachments, artifacts). */
    suspend fun purgeFromTrash(id: String) {
        call { http.delete("$baseUrl/v1/history/trash/${seg(id)}") { auth() } }
    }

    /** «Svuota cestino». */
    suspend fun emptyTrash() {
        call { http.delete("$baseUrl/v1/history/trash") { auth() } }
    }

    suspend fun regenerate(id: String, model: String? = null, thinking: Boolean? = null, reasoningLevel: String? = null): RegenerateResponse =
        send("/v1/history/conversations/${seg(id)}/regenerate", Verb.POST,
            BrainJson.encodeToString(RegenerateRequest.serializer(), RegenerateRequest(model, thinking, reasoningLevel)), RegenerateResponse.serializer())

    /**
     * SPEC §193.2: ask ANOTHER model — an API model of yours — for an independent opinion on the conversation, without
     * changing its model; the answer joins the chat. 422 `advisor.model`, 402 `models.budget_exceeded`, 409 `advisor.empty`.
     */
    suspend fun secondOpinion(id: String, model: String, question: String = ""): io.github.enricof64.eri.shared.history.SecondOpinionResult =
        send("/v1/history/conversations/${seg(id)}/second-opinion", Verb.POST,
            BrainJson.encodeToString(io.github.enricof64.eri.shared.history.SecondOpinionRequest.serializer(),
                io.github.enricof64.eri.shared.history.SecondOpinionRequest(model, question)),
            io.github.enricof64.eri.shared.history.SecondOpinionResult.serializer())

    /** Make the branch through [messageId] the active one; returns the new page. */
    suspend fun switchBranch(id: String, messageId: String): ConversationPage =
        send("/v1/history/conversations/${seg(id)}/branch", Verb.POST,
            BrainJson.encodeToString(BranchRequest.serializer(), BranchRequest(messageId)), ConversationPage.serializer())

    /** Move turns of an assistant/api conversation into a new chat (SPEC §16.5). */
    suspend fun promote(id: String, body: PromoteRequest): PromoteResponse =
        send("/v1/history/conversations/${seg(id)}/promote", Verb.POST,
            BrainJson.encodeToString(PromoteRequest.serializer(), body), PromoteResponse.serializer())

    // ── «Non va» (SPEC §152) ─────────────────────────────────────────────────
    /** The person's report on answer [messageId] and its diagnosis; `feedback` null = none yet. */
    suspend fun feedback(id: String, messageId: String): io.github.enricof64.eri.shared.history.ChatFeedbackResponse =
        getJson("/v1/history/conversations/${seg(id)}/messages/${seg(messageId)}/feedback",
            io.github.enricof64.eri.shared.history.ChatFeedbackResponse.serializer())

    /** «Non va»: queue the diagnosis (a second call returns the same report). 403 `feedback.forbidden`. */
    suspend fun sendFeedback(id: String, messageId: String, note: String): io.github.enricof64.eri.shared.history.ChatFeedbackResponse =
        send("/v1/history/conversations/${seg(id)}/messages/${seg(messageId)}/feedback", Verb.POST,
            BrainJson.encodeToString(io.github.enricof64.eri.shared.history.ChatFeedbackRequest.serializer(),
                io.github.enricof64.eri.shared.history.ChatFeedbackRequest(note)),
            io.github.enricof64.eri.shared.history.ChatFeedbackResponse.serializer())

    /** The active branch as Markdown (to share). */
    suspend fun exportMarkdown(id: String): String =
        call { http.get("$baseUrl/v1/history/conversations/${seg(id)}/export") { auth(); parameter("format", "markdown") } }.bodyAsText()

    // ── context and condensation (SPEC §34) ─────────────────────────────────
    /** «Condensa ora»: 409 `context.nothing_to_condense` / `context.busy` / `history.read_only`, 503 `context.condense_failed`. */
    suspend fun condense(id: String): io.github.enricof64.eri.shared.history.CondenseResult =
        send("/v1/history/conversations/${seg(id)}/condense", Verb.POST, "{}", io.github.enricof64.eri.shared.history.CondenseResult.serializer())

    // ── citations and chat preferences (SPEC §37) ─────────────────────────────
    /**
     * A cited Brain document: its title and chunks. [docId] goes in the query,
     * not the path: Nextcloud ids start with `/` and a proxy would merge the slashes.
     */
    suspend fun document(docId: String, userId: String?): io.github.enricof64.eri.shared.history.BrainDocument =
        getJson("/v1/app/document", io.github.enricof64.eri.shared.history.BrainDocument.serializer()) {
            parameter("doc_id", docId)
            userId?.let { parameter("user_id", it) }
        }

    /**
     * SPEC §156: the original PDF of a cited document, from the `file_url` of
     * [document] (a path under the API base, token in the header). Only that
     * route is followed: a `file_url` pointing anywhere else is refused.
     */
    suspend fun documentFile(fileUrl: String): ByteArray {
        val path = fileUrl.trim()
        if (!isDocumentFilePath(path)) throw BrainApiException(0, "request.invalid", "unexpected file_url")
        return call { http.get("$baseUrl$path") { auth() } }.bodyAsBytes()
    }

    suspend fun chatPrefs(): io.github.enricof64.eri.shared.history.ChatPrefs =
        getJson("/v1/app/chat/prefs", io.github.enricof64.eri.shared.history.ChatPrefs.serializer())

    suspend fun setChatPrefs(prefs: io.github.enricof64.eri.shared.history.ChatPrefs): io.github.enricof64.eri.shared.history.ChatPrefs =
        send("/v1/app/chat/prefs", Verb.PUT,
            BrainJson.encodeToString(io.github.enricof64.eri.shared.history.ChatPrefs.serializer(), prefs),
            io.github.enricof64.eri.shared.history.ChatPrefs.serializer())

    /**
     * SPEC §313.1: a signed link (5 min) to the stored attachment [id], for the system viewer, which cannot send `Authorization`.
     * 404 = no stored copy any more. The returned `url` is a path: prefix it with [baseUrl]; never log or keep it.
     */
    suspend fun attachmentLink(id: String): io.github.enricof64.eri.shared.history.AttachmentLink =
        send("/v1/history/attachments/${seg(id)}/link", Verb.POST, "{}", io.github.enricof64.eri.shared.history.AttachmentLink.serializer())

    /**
     * SPEC §313.1: the bytes of stored attachment [id] with the session's Bearer token (no signed link, so nothing to leak):
     * the 480 px WebP when [thumb], else the original. 404 = no stored copy.
     */
    suspend fun attachmentBytes(id: String, thumb: Boolean): ByteArray =
        call { http.get("$baseUrl/v1/history/attachments/${seg(id)}") { auth(); parameter("variant", if (thumb) "thumb" else "original") } }.bodyAsBytes()

    // ── in-chat timers (SPEC §33) ───────────────────────────────────────────
    /** `cancel` (and, for timers without a phone behind them, `pause` / `resume` / `add`). */
    suspend fun timerAction(id: String, action: String): io.github.enricof64.eri.shared.history.ChatTimer =
        send("/v1/timers/${seg(id)}/${seg(action)}", Verb.POST, "{}", io.github.enricof64.eri.shared.history.ChatTimer.serializer())

    /**
     * The phone's Clock timer after the turn (SPEC §33.4): `set` BEFORE starting
     * a deferred Clock timer (409 = too late, don't start it), `failed` if it
     * then did not start, so the server sends the end push.
     */
    suspend fun timerPhone(id: String, state: String): io.github.enricof64.eri.shared.history.ChatTimer =
        send("/v1/timers/${seg(id)}/phone", Verb.POST,
            kotlinx.serialization.json.buildJsonObject { put("state", kotlinx.serialization.json.JsonPrimitive(state)) }.toString(),
            io.github.enricof64.eri.shared.history.ChatTimer.serializer())

    // ── chat board (SPEC §915) ──────────────────────────────────────────────
    /** The board task: its compact snapshot, to draw a stored `board` entry when a chat is reopened. */
    suspend fun boardTask(id: String): io.github.enricof64.eri.shared.history.BoardTask =
        getJson("/v1/app/tasks-bg/${seg(id)}", io.github.enricof64.eri.shared.history.BoardTask.serializer())

    /** `cancel` stops the whole board; `board/start` skips the countdown; `board/cards/{card}/stop` stops one card. */
    suspend fun boardAction(id: String, path: String): io.github.enricof64.eri.shared.history.BoardTask =
        send("/v1/app/tasks-bg/${seg(id)}/$path", Verb.POST, "{}", io.github.enricof64.eri.shared.history.BoardTask.serializer())

    // ── artifacts (SPEC §18.2) ──────────────────────────────────────────────
    /** The artifacts of a conversation, each with its versions. */
    suspend fun artifacts(conversationId: String): ArtifactList =
        getJson("/v1/history/conversations/${seg(conversationId)}/artifacts", ArtifactList.serializer())

    /** Every artifact the user can read, across conversations, newest first ([before] = `next_before`). */
    suspend fun allArtifacts(before: Double? = null, limit: Int = 50): ArtifactPage =
        getJson("/v1/artifacts", ArtifactPage.serializer()) {
            before?.let { parameter("before", it) }
            parameter("limit", limit)
        }

    /** One version of an artifact with its content (null = the latest). */
    suspend fun artifact(id: String, version: Int? = null): ArtifactContent =
        getJson("/v1/artifacts/${seg(id)}", ArtifactContent.serializer()) {
            version?.let { parameter("version", it) }
        }

    /**
     * The self-contained viewer document of a version (§17.3), fetched with the
     * token in the header: it never goes into a URL or a WebView cookie. Up to a
     * few MB (mermaid inlines its renderer); OkHttp decompresses gzip itself.
     */
    suspend fun renderArtifact(id: String, version: Int?, theme: String, lang: String): String =
        call {
            http.get("$baseUrl/v1/artifacts/${seg(id)}/render") {
                auth()
                version?.let { parameter("version", it) }
                parameter("theme", theme)
                parameter("lang", lang)
            }
        }.bodyAsText()

    /**
     * The raw bytes of a version (`/download`): the only way to get a binary
     * artifact (`binary: true`, e.g. a PDF), whose JSON `content` is only a summary.
     * Same auth as the other artifact calls (token in the header).
     */
    suspend fun downloadArtifact(id: String, version: Int? = null): ByteArray =
        call {
            http.get("$baseUrl/v1/artifacts/${seg(id)}/download") {
                auth()
                version?.let { parameter("version", it) }
            }
        }.bodyAsBytes()

    /**
     * #354: an action tapped in an OpenUI card. The server never runs it: it
     * checks the frozen action and the caller, then creates an approval request.
     */
    suspend fun cardAction(id: String, version: Int, action: String, form: Map<String, String>): CardActionResult =
        send("/v1/artifacts/${seg(id)}/action", Verb.POST,
            BrainJson.encodeToString(CardActionRequest.serializer(), CardActionRequest(version, action, form)),
            CardActionResult.serializer())

    // ── «Share with a link» for an artifact (docs/dev/share-sources.md) ─────
    suspend fun artifactShareConfig(): io.github.enricof64.eri.shared.history.ArtifactShareConfig =
        getJson("/v1/artifact-share/config", io.github.enricof64.eri.shared.history.ArtifactShareConfig.serializer())

    suspend fun artifactShareLinks(id: String): io.github.enricof64.eri.shared.history.ArtifactShareLinks =
        getJson("/v1/artifacts/${seg(id)}/share-links", io.github.enricof64.eri.shared.history.ArtifactShareLinks.serializer())

    /** Saves the version into the person's ERI Files and makes the link. A field left null is left out (no password = generated). */
    suspend fun createArtifactShare(id: String, version: Int?, days: Int, password: String?, maxDownloads: Int?): io.github.enricof64.eri.shared.history.ArtifactShareMade =
        send("/v1/artifacts/${seg(id)}/share-links", Verb.POST,
            BrainJson.encodeToString(JsonObject.serializer(), buildJsonObject {
                version?.let { put("version", JsonPrimitive(it)) }
                put("days", JsonPrimitive(days))
                password?.let { put("password", JsonPrimitive(it)) }
                maxDownloads?.let { put("max_downloads", JsonPrimitive(it)) }
            }),
            io.github.enricof64.eri.shared.history.ArtifactShareMade.serializer())

    suspend fun revokeArtifactShare(id: String, shareId: String) {
        call { http.delete("$baseUrl/v1/artifacts/${seg(id)}/share-links/${seg(shareId)}") { auth() } }
    }

    // ── mechanics (same as BrainApi) ────────────────────────────────────────
    private enum class Verb { POST, PATCH, PUT }

    private fun seg(s: String) = s.encodeURLPathPart()

    private suspend fun <T> getJson(path: String, ser: KSerializer<T>, block: HttpRequestBuilder.() -> Unit = {}): T =
        decode(call { http.get("$baseUrl$path") { auth(); block() } }, ser)

    private suspend fun <T> send(path: String, verb: Verb, json: String, ser: KSerializer<T>): T =
        decode(call {
            val build: HttpRequestBuilder.() -> Unit = {
                auth()
                contentType(ContentType.Application.Json)
                setBody(json)
            }
            when (verb) {
                Verb.POST -> http.post("$baseUrl$path", build)
                Verb.PATCH -> http.patch("$baseUrl$path", build)
                Verb.PUT -> http.put("$baseUrl$path", build)
            }
        }, ser)

    private fun HttpRequestBuilder.auth() = bearerAuth(token)

    private suspend fun call(block: suspend () -> HttpResponse): HttpResponse {
        val resp = try {
            block()
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            throw BrainApiException(0, "network", e.message ?: e::class.simpleName ?: "network error", e)
        }
        if (!resp.status.isSuccess()) {
            val text = runCatching { resp.bodyAsText() }.getOrDefault("")
            val detail = runCatching { BrainJson.decodeFromString(ApiErrorBody.serializer(), text).error }.getOrNull()
            throw BrainApiException(
                status = resp.status.value,
                code = detail?.code ?: "http_${resp.status.value}",
                message = detail?.message ?: text.take(200).ifBlank { resp.status.description },
            )
        }
        return resp
    }

    private suspend fun <T> decode(resp: HttpResponse, ser: KSerializer<T>): T {
        val text = resp.bodyAsText()
        return try {
            BrainJson.decodeFromString(ser, text)
        } catch (e: Exception) {
            throw BrainApiException(resp.status.value, "decode", "Unexpected response format: ${e.message}", e)
        }
    }

    companion object {
        /** PATCH body with only the fields that change; `project_id: null` = no project, `agent_id: null` = plain assistant. */
        fun patchBody(p: ConversationPatch): JsonObject = buildJsonObject {
            p.title?.let { put("title", JsonPrimitive(it)) }
            p.pinned?.let { put("pinned", JsonPrimitive(it)) }
            p.archived?.let { put("archived", JsonPrimitive(it)) }
            p.model?.let { put("model", JsonPrimitive(it)) }
            p.style?.let { put("style", JsonPrimitive(it)) }
            when (val t = p.project) {
                ProjectTarget.None -> put("project_id", JsonNull)
                is ProjectTarget.Into -> put("project_id", JsonPrimitive(t.projectId))
                null -> Unit
            }
            when (val a = p.agent) {
                AgentTarget.None -> put("agent_id", JsonNull)
                is AgentTarget.Use -> put("agent_id", JsonPrimitive(a.agentId))
                null -> Unit
            }
            p.knowledgeFolders?.let { l ->
                put("knowledge_folders", BrainJson.encodeToJsonElement(
                    kotlinx.serialization.builtins.ListSerializer(KnowledgeFolder.serializer()), l))
            }
        }
    }
}

@kotlinx.serialization.Serializable
data class CardActionRequest(val version: Int, val action: String, val form: Map<String, String> = emptyMap())

/** `status`: created | duplicate | too_many | undelivered. */
@kotlinx.serialization.Serializable
data class CardActionResult(val status: String = "")

/** SPEC §156: the only path a document's `file_url` may name (relative, no scheme, no `..`). */
fun isDocumentFilePath(path: String): Boolean =
    (path == "/v1/app/document/file" || path.startsWith("/v1/app/document/file?")) && ".." !in path.substringBefore('?')
