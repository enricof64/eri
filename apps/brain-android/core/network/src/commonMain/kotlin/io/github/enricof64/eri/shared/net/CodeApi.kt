// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared.net

import io.github.enricof64.eri.shared.history.ImageModelOffer
import io.github.enricof64.eri.shared.history.UsageReport
import io.github.enricof64.eri.shared.history.CodeCapabilities
import io.github.enricof64.eri.shared.history.CodeCatalog
import io.github.enricof64.eri.shared.history.CodeCatalogAll
import io.github.enricof64.eri.shared.history.CodeCheckResult
import io.github.enricof64.eri.shared.history.CodeCheckout
import io.github.enricof64.eri.shared.history.CodeCreateRequest
import io.github.enricof64.eri.shared.history.CodeAdvisor
import io.github.enricof64.eri.shared.history.CodeAdvisorRequest
import io.github.enricof64.eri.shared.history.CodeModelChangeRequest
import io.github.enricof64.eri.shared.history.CodeDiff
import io.github.enricof64.eri.shared.history.CodeEventsSnapshot
import io.github.enricof64.eri.shared.history.CodeForkCleanup
import io.github.enricof64.eri.shared.history.CodeForkCleanupRequest
import io.github.enricof64.eri.shared.history.CodeForkList
import io.github.enricof64.eri.shared.history.CodeFinishRequest
import io.github.enricof64.eri.shared.history.CodeFinishResult
import io.github.enricof64.eri.shared.history.CodeFileList
import io.github.enricof64.eri.shared.history.CodeFileSource
import io.github.enricof64.eri.shared.history.CodeFiles
import io.github.enricof64.eri.shared.history.CodeMessageRequest
import io.github.enricof64.eri.shared.history.CodeModeRequest
import io.github.enricof64.eri.shared.history.CodeModeResult
import io.github.enricof64.eri.shared.history.CodeCliEvents
import io.github.enricof64.eri.shared.history.CodeRemote
import io.github.enricof64.eri.shared.history.RemoteConfig
import io.github.enricof64.eri.shared.history.RemoteFrame
import io.github.enricof64.eri.shared.history.RemoteMachine
import io.github.enricof64.eri.shared.history.RemoteMachineList
import io.github.enricof64.eri.shared.history.RemoteRequest
import io.github.enricof64.eri.shared.history.RemoteRequestList
import io.github.enricof64.eri.shared.history.RemoteSent
import io.github.enricof64.eri.shared.history.CodeSessionModeRequest
import io.github.enricof64.eri.shared.history.CodePermissionRequest
import io.github.enricof64.eri.shared.history.CodePermissionResult
import io.github.enricof64.eri.shared.history.CodeModelList
import io.github.enricof64.eri.shared.history.CodePlanResponse
import io.github.enricof64.eri.shared.history.CodePlanReviewRequest
import io.github.enricof64.eri.shared.history.CodeForgeConnection
import io.github.enricof64.eri.shared.history.CodeProjectList
import io.github.enricof64.eri.shared.history.CodeSession
import io.github.enricof64.eri.shared.history.CodeSessionList
import io.github.enricof64.eri.shared.history.CodeProjectsSpaceResponse
import io.github.enricof64.eri.shared.history.NewProjectRequest
import io.github.enricof64.eri.shared.history.NewProjectResult
import io.github.enricof64.eri.shared.history.NewProjectSpace
import io.github.enricof64.eri.shared.history.PaidUsage
import io.github.enricof64.eri.shared.model.ApiErrorBody
import io.github.enricof64.eri.shared.model.ApprovalDecision
import io.github.enricof64.eri.shared.model.ApprovalRequest
import io.github.enricof64.eri.shared.model.BrainJson
import io.ktor.client.HttpClient
import io.ktor.client.plugins.HttpTimeoutConfig
import io.ktor.client.plugins.timeout
import io.ktor.client.request.HttpRequestBuilder
import io.ktor.client.request.bearerAuth
import io.ktor.client.request.delete
import io.ktor.client.request.get
import io.ktor.client.request.header
import io.ktor.client.request.parameter
import io.ktor.client.request.post
import io.ktor.client.request.prepareGet
import io.ktor.client.request.setBody
import io.ktor.client.statement.HttpResponse
import io.ktor.client.statement.bodyAsBytes
import io.ktor.client.statement.bodyAsChannel
import io.ktor.client.statement.bodyAsText
import io.ktor.http.ContentType
import io.ktor.http.contentType
import io.ktor.http.encodeURLPathPart
import io.ktor.http.isSuccess
import io.ktor.utils.io.readAvailable
import io.ktor.utils.io.readUTF8Line
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.channelFlow
import kotlinx.serialization.KSerializer
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import kotlinx.serialization.json.jsonObject

/**
 * ERI Code (SPEC §25) for ONE profile: projects, models, sessions, the live
 * event stream, diff, check, finish, and the phone approvals of a session.
 * Same host, token and error handling ([BrainApiException]) as [HistoryApi].
 */
class CodeApi(
    serverUrl: String,
    private val token: String,
    private val http: HttpClient,
) {
    val baseUrl: String = normalizeServerUrl(serverUrl)

    suspend fun projects(): CodeProjectList =
        get("/v1/code/projects", CodeProjectList.serializer()) { parameter("details", "true") }

    /** SPEC §112: create a new project (scratch, fork, or local). */
    suspend fun newProject(body: NewProjectRequest): NewProjectResult =
        post("/v1/code/projects", BrainJson.encodeToString(NewProjectRequest.serializer(), body), NewProjectResult.serializer())

    /** SPEC §112: poll the status of a new project creation. */
    suspend fun newProjectStatus(key: String): NewProjectResult =
        get("/v1/code/projects/new/${seg(key)}", NewProjectResult.serializer())

    /** SPEC §126: the personal context's default space for «Nuovo progetto» (a work space it was set to, else personal). */
    suspend fun projectsSpace(): NewProjectSpace =
        get("/v1/code/projects/space", CodeProjectsSpaceResponse.serializer()).space

    /** SPEC §112: «Approva» / «Nega» on a new-project card (same endpoint as every approval). */
    suspend fun decideApproval(approvalId: String, decision: String, nonce: String): ApprovalRequest =
        post("/v1/app/approvals/${seg(approvalId)}",
            BrainJson.encodeToString(ApprovalDecision.serializer(), ApprovalDecision(decision, nonce)),
            ApprovalRequest.serializer())

    /** The forge connections: the personal ones, or those of work space [spaceId] (SPEC §54.7). */
    suspend fun connections(spaceId: String? = null): List<CodeForgeConnection> =
        get("/v1/code/connections", CodeConnectionList.serializer()) {
            spaceId?.takeIf { it.startsWith("ws_") }?.let { parameter("space_id", it) }
        }.connections

    suspend fun models(): CodeModelList = get("/v1/code/models", CodeModelList.serializer()).recordReasoningLabels()

    /** SPEC §86: the local forks of a main project folder, with their state. */
    suspend fun forks(project: String, fresh: Boolean = false): CodeForkList =
        get("/v1/code/forks", CodeForkList.serializer()) { parameter("project", project); if (fresh) parameter("fresh", "true") }

    /** SPEC §86: remove the merged, clean forks of [project] ([paths] empty = all of them). */
    suspend fun cleanForks(project: String, paths: List<String> = emptyList()): CodeForkCleanup =
        post("/v1/code/forks/cleanup", BrainJson.encodeToString(CodeForkCleanupRequest.serializer(),
            CodeForkCleanupRequest(project, paths)), CodeForkCleanup.serializer())

    /**
     * The project picker (SPEC §28.1): local projects with GitHub/Forgejo/graph
     * badges and the connections to clone from. An older server (404) has only
     * `/v1/code/projects`: its folders, without forges.
     */
    suspend fun catalog(): CodeCatalog = try {
        get("/v1/code/catalog", CodeCatalog.serializer())
    } catch (e: BrainApiException) {
        if (e.status == 404) CodeCatalog(projects = projects().results) else throw e
    }

    /**
     * #30: the one project list of the ERI Code owner (`GET /v1/code/catalog/all`): the projects of
     * every space with their local folders, and the folders of no project. Null when the server
     * does not offer it (older server, not the owner, not the personal space).
     */
    /** SPEC §147: how ERI Code opens [projectId] («Manda a ERI Code»); 404/409 = none. */
    suspend fun checkout(projectId: String): CodeCheckout? = try {
        get("/v1/code/projects/${seg(projectId)}/checkout", CodeCheckout.serializer())
    } catch (e: BrainApiException) {
        if (e.status in setOf(403, 404, 409)) null else throw e
    }

    suspend fun catalogAll(): CodeCatalogAll? = try {
        get("/v1/code/catalog/all", CodeCatalogAll.serializer())
    } catch (e: BrainApiException) {
        if (e.status in setOf(403, 404, 409)) null else throw e
    }

    /**
     * The shared model registry for [use] (`chat` | `code`, SPEC §25.4): any
     * profile may read it; paid models appear only for paid users (P3).
     */
    suspend fun registry(use: String = "chat"): CodeModelList =
        get("/v1/models/registry", CodeModelList.serializer()) { parameter("use", use) }.recordReasoningLabels()

    /**
     * The composer's «Generate image» (SPEC §712): is it offered to this person, and with which models.
     * A server without the endpoint (404) or any failure offers nothing: the entry stays hidden.
     */
    suspend fun imageModels(): ImageModelOffer = try {
        get("/v1/app/image-models", ImageModelOffer.serializer())
    } catch (e: BrainApiException) {
        ImageModelOffer()
    }

    /** What a conversation or a Code session ([ref]) cost on paid models (P3). */
    suspend fun paidUsage(ref: String, days: Int = 30): PaidUsage =
        get("/v1/models/paid/usage", PaidUsage.serializer()) { parameter("ref", ref); parameter("days", days) }

    /**
     * What the assistant used, per day, model or agent (`GET /v1/usage`, brain-assist SPEC §1007). A server without it (404)
     * or any failure gives null: the screen then says it is not available. [scope] `system` is answered to an administrator only.
     */
    suspend fun usage(days: Int, group: String, scope: String = "me"): UsageReport? = try {
        get("/v1/usage", UsageReport.serializer()) { parameter("days", days); parameter("group", group); parameter("scope", scope) }
    } catch (e: BrainApiException) {
        if (e.status == 404) null else throw e
    }

    /** The forges for push / draft PR. A server without the endpoint (404) has none. */
    suspend fun capabilities(): CodeCapabilities = try {
        get("/v1/code/capabilities", CodeCapabilities.serializer())
    } catch (e: BrainApiException) {
        if (e.status == 404) CodeCapabilities() else throw e
    }

    /** [includeCli]: also the `eri` CLI's mirrored sessions (`origin: "cli"`, SPEC §253); an older server ignores it. */
    suspend fun sessions(limit: Int = 50, includeCli: Boolean = false): CodeSessionList =
        get("/v1/code/sessions", CodeSessionList.serializer()) {
            parameter("limit", limit)
            if (includeCli) parameter("include", "cli")
        }

    /** The events of a mirrored terminal session after [after] (SPEC §253), at most [limit]; read only. */
    suspend fun cliEvents(id: String, after: Int = -1, limit: Int = 200): CodeCliEvents =
        get("/v1/code/cli/sessions/${seg(id)}/events", CodeCliEvents.serializer()) {
            parameter("after", after); parameter("limit", limit)
        }

    // ── SPEC §771: a QuERI session driven from the phone ─────────────────────────

    /** `enabled: false` (or a 404) = the server does not offer remote control. */
    suspend fun remoteConfig(): RemoteConfig = try {
        get("/v1/code/cli/remote/config", RemoteConfig.serializer())
    } catch (e: BrainApiException) {
        if (e.status == 404) RemoteConfig() else throw e
    }

    suspend fun remoteMachines(): List<RemoteMachine> =
        get("/v1/code/cli/remote/machines", RemoteMachineList.serializer()).results

    suspend fun remoteRequests(machineId: String): List<RemoteRequest> =
        get("/v1/code/cli/remote/machines/${seg(machineId)}/requests", RemoteRequestList.serializer()).results

    /** A prompt, an interrupt, a mode change or an answer (closed bodies of [io.github.enricof64.eri.shared.history.CodeRemote]). */
    suspend fun remoteMessage(machineId: String, body: JsonObject): RemoteSent =
        post("/v1/code/cli/remote/machines/${seg(machineId)}/message", BrainJson.encodeToString(JsonObject.serializer(), body), RemoteSent.serializer())

    /** «Scollega»: the machine's secret dies, open requests close, a running turn stops. */
    suspend fun remoteRevoke(machineId: String) {
        post("/v1/code/cli/remote/machines/${seg(machineId)}/revoke", "{}", JsonObject.serializer())
    }

    /**
     * The live stream of a mirrored session (SSE; `event:` mirror | state | request | ack), from [after]. `null` is a
     * keep-alive. It ends when the server closes it (about every 5 minutes): the caller reconnects from the last seq seen.
     */
    fun cliStream(id: String, after: Int): Flow<RemoteFrame?> = channelFlow {
        val stmt = http.prepareGet("$baseUrl/v1/code/cli/sessions/${seg(id)}/stream") {
            auth()
            parameter("after", after)
            header("Accept", "text/event-stream")
            header("Last-Event-ID", after.toString())
            timeout { requestTimeoutMillis = HttpTimeoutConfig.INFINITE_TIMEOUT_MS }
        }
        val parser = SseParser()
        try {
            stmt.execute { resp ->
                check(resp)
                val ch = resp.bodyAsChannel()
                while (true) {
                    val line = ch.readUTF8Line() ?: break
                    when (val out = parser.line(line)) {
                        SseParser.Ping -> send(null)
                        is SseParser.Event -> CodeRemote.parseFrame(out.event, out.data)?.let { send(it) }
                        null -> Unit
                    }
                }
            }
        } catch (e: CancellationException) {
            throw e
        } catch (e: BrainApiException) {
            throw e
        } catch (e: Exception) {
            throw BrainApiException(0, "network", e.message ?: e::class.simpleName ?: "network error", e)
        }
    }

    /** Deletes a mirrored terminal session from the server (the terminal's own copy is untouched). */
    suspend fun deleteCli(id: String) {
        call { http.delete("$baseUrl/v1/code/cli/sessions/${seg(id)}") { auth() } }
    }

    suspend fun session(id: String): CodeSession = get("/v1/code/sessions/${seg(id)}", CodeSession.serializer())

    suspend fun create(body: CodeCreateRequest): CodeSession =
        post("/v1/code/sessions", BrainJson.encodeToString(CodeCreateRequest.serializer(), body), CodeSession.serializer())

    /** Events after [after], without waiting (the history of a session when it opens). */
    suspend fun eventsSnapshot(id: String, after: Int = 0): CodeEventsSnapshot =
        get("/v1/code/sessions/${seg(id)}/events", CodeEventsSnapshot.serializer()) {
            parameter("after", after); parameter("wait", 0)
        }

    /**
     * The live stream (SSE, `id: <seq>` + `data: <event>`) from [after]; `null`
     * is a keep-alive. It ends when the server closes it: the caller reconnects
     * from the last seq it saw.
     *
     * `view=1`: this screen shows the session (the app is in the foreground): the
     * server shows its approvals here instead of a push (SPEC §26.3). The caller
     * closes the stream when the app goes to the background.
     */
    fun events(id: String, after: Int): Flow<JsonObject?> = channelFlow {   // not `flow`: `execute` may resume on another dispatcher (Darwin engine)
        val stmt = http.prepareGet("$baseUrl/v1/code/sessions/${seg(id)}/events") {
            auth()
            parameter("after", after)
            parameter("view", 1)
            header("Accept", "text/event-stream")
            timeout { requestTimeoutMillis = HttpTimeoutConfig.INFINITE_TIMEOUT_MS }
        }
        val parser = SseParser()
        try {
            stmt.execute { resp ->
                check(resp)
                val ch = resp.bodyAsChannel()
                while (true) {
                    val line = ch.readUTF8Line() ?: break
                    when (val out = parser.line(line)) {
                        SseParser.Ping -> send(null)
                        is SseParser.Event -> runCatching { BrainJson.parseToJsonElement(out.data).jsonObject }
                            .getOrNull()?.let { send(it) }
                        null -> Unit
                    }
                }
            }
        } catch (e: CancellationException) {
            throw e
        } catch (e: BrainApiException) {
            throw e
        } catch (e: Exception) {
            throw BrainApiException(0, "network", e.message ?: e::class.simpleName ?: "network error", e)
        }
    }

    suspend fun message(id: String, text: String, delivery: String = "prompt",
                        attachments: List<String> = emptyList()): JsonObject =
        post("/v1/code/sessions/${seg(id)}/message",
            BrainJson.encodeToString(CodeMessageRequest.serializer(),
                CodeMessageRequest(text, delivery, attachments)), JsonObject.serializer())

    /**
     * SPEC §25.18: store a phone file in the session's workspace (`.uploads/`).
     * The raw bytes go in the body, the name in `X-File-Name`; the same name
     * replaces the previous file (the phone's "the updated plan file").
     */
    suspend fun uploadFile(id: String, name: String, bytes: ByteArray): JsonObject =
        decode(call {
            http.post("$baseUrl/v1/code/sessions/${seg(id)}/files") {
                auth()
                header("X-File-Name", name)
                contentType(ContentType.Application.OctetStream)
                setBody(bytes)
                timeout { requestTimeoutMillis = 11 * 60_000L; socketTimeoutMillis = 11 * 60_000L }
            }
        }, JsonObject.serializer())

    /** SPEC §25.18: the bytes of one uploaded file (the phone renders the images in the chat). */
    suspend fun fileBytes(id: String, name: String): ByteArray =
        call { http.get("$baseUrl/v1/code/sessions/${seg(id)}/files/${seg(name)}") { auth() } }.bodyAsBytes()

    /**
     * SPEC §137: one file the agent shared, streamed chunk by chunk into [sink]
     * (an APK can be hundreds of MB: never held whole in memory). Returns the
     * bytes written. [fileId] must be the 12 hex chars of the card.
     */
    suspend fun downloadShared(id: String, fileId: String, sink: suspend (ByteArray, Int) -> Unit): Long {
        if (!SHARED_FILE_ID.matches(fileId)) throw BrainApiException(404, "share.missing", "no such shared file")
        val stmt = http.prepareGet("$baseUrl/v1/code/sessions/${seg(id)}/shared/$fileId") {
            auth()
            timeout { requestTimeoutMillis = 60 * 60_000L; socketTimeoutMillis = 120_000L }
        }
        try {
            return stmt.execute { resp ->
                check(resp)
                val ch = resp.bodyAsChannel()
                val buf = ByteArray(64 * 1024)
                var total = 0L
                while (true) {
                    val n = ch.readAvailable(buf, 0, buf.size)
                    if (n < 0) break
                    if (n > 0) {
                        sink(buf, n)
                        total += n
                    }
                }
                total
            }
        } catch (e: CancellationException) {
            throw e
        } catch (e: BrainApiException) {
            throw e
        } catch (e: Exception) {
            throw BrainApiException(0, "network", e.message ?: e::class.simpleName ?: "network error", e)
        }
    }

    // ── SPEC §147: the read-only file browser ───────────────────────────────

    private fun filesPrefix(src: CodeFileSource): String =
        "/v1/code/${if (src.kind == CodeFileSource.Kind.PROJECT) "projects" else "sessions"}/${seg(src.id)}"

    private fun HttpRequestBuilder.fileParams(src: CodeFileSource, path: String) {
        if (path.isNotEmpty()) parameter("path", path)
        src.folder?.let { parameter("folder", it) }
        src.space?.let { parameter("space", it) }
    }

    /** One folder of a project's local folder or of a session's workspace ([path] relative, "" = root). */
    suspend fun files(src: CodeFileSource, path: String = ""): CodeFileList {
        val p = CodeFiles.normRel(path)
        if (path.isNotEmpty() && p.isEmpty()) throw BrainApiException(404, "browse.not_found", "no such folder")
        return get(filesPrefix(src) + "/files", CodeFileList.serializer()) { fileParams(src, p) }
    }

    /** A file's preview bytes (the server caps them: 413 `browse.too_large`, 415 `browse.binary`). */
    suspend fun filePreview(src: CodeFileSource, path: String): ByteArray {
        val p = CodeFiles.normRel(path)
        if (p.isEmpty()) throw BrainApiException(404, "browse.not_found", "no such file")
        return call {
            http.get("$baseUrl${filesPrefix(src)}/file") { auth(); fileParams(src, p); parameter("mode", "preview") }
        }.bodyAsBytes()
    }

    /** A file, streamed in 64 KB chunks into [sink] (never held whole in memory). Returns the bytes written. */
    suspend fun downloadFile(src: CodeFileSource, path: String, sink: suspend (ByteArray, Int) -> Unit): Long {
        val p = CodeFiles.normRel(path)
        if (p.isEmpty()) throw BrainApiException(404, "browse.not_found", "no such file")
        val stmt = http.prepareGet("$baseUrl${filesPrefix(src)}/file") {
            auth(); fileParams(src, p); parameter("mode", "download")
            timeout { requestTimeoutMillis = 60 * 60_000L; socketTimeoutMillis = 120_000L }
        }
        try {
            return stmt.execute { resp ->
                check(resp)
                val ch = resp.bodyAsChannel()
                val buf = ByteArray(64 * 1024)
                var total = 0L
                while (true) {
                    val n = ch.readAvailable(buf, 0, buf.size)
                    if (n < 0) break
                    if (n > 0) {
                        sink(buf, n)
                        total += n
                    }
                }
                total
            }
        } catch (e: CancellationException) {
            throw e
        } catch (e: BrainApiException) {
            throw e
        } catch (e: Exception) {
            throw BrainApiException(0, "network", e.message ?: e::class.simpleName ?: "network error", e)
        }
    }

    suspend fun resume(id: String): JsonObject = post("/v1/code/sessions/${seg(id)}/resume", "{}", JsonObject.serializer())

    suspend fun abort(id: String): JsonObject = post("/v1/code/sessions/${seg(id)}/abort", "{}", JsonObject.serializer())

    /** «Compatta ora»: the agent condenses its context (idle sessions; 409 `session.busy` / `compact.empty`). */
    suspend fun compact(id: String): JsonObject = post("/v1/code/sessions/${seg(id)}/compact", "{}", JsonObject.serializer())

    /**
     * `!<command>` (SPEC §27.10): the owner's own composer keystroke IS the authorization, so this
     * calls brain-assist's bypass straight away — same host_exec path, minus the phone-approval wait.
     * The answer is `{output}` or `{error}` (hostops' own shape, passed straight through three layers).
     */
    suspend fun directExec(id: String, command: String): JsonObject =
        post("/v1/code/sessions/${seg(id)}/direct-exec", buildJsonObject { put("command", command) }.toString(), JsonObject.serializer())

    suspend fun diff(id: String): CodeDiff = get("/v1/code/sessions/${seg(id)}/diff", CodeDiff.serializer())

    suspend fun check(id: String): CodeCheckResult = post("/v1/code/sessions/${seg(id)}/check", "{}", CodeCheckResult.serializer())

    suspend fun finish(id: String, body: CodeFinishRequest): CodeFinishResult =
        post("/v1/code/sessions/${seg(id)}/finish", BrainJson.encodeToString(CodeFinishRequest.serializer(), body),
            CodeFinishResult.serializer())

    suspend fun delete(id: String) {
        call { http.delete("$baseUrl/v1/code/sessions/${seg(id)}") { auth() } }
    }

    /** A phone approval; the nonce is there only for a token allowed to approve (403 otherwise). */
    suspend fun approval(approvalId: String): ApprovalRequest =
        get("/v1/app/approvals/${seg(approvalId)}", ApprovalRequest.serializer())

    /** Approve or deny [key] (a runner request id, `start` or `pr`) of the session: same rules as §15. */
    suspend fun decide(id: String, key: String, decision: String, nonce: String, remember: Boolean = false): ApprovalRequest {
        val jsonBody = buildJsonObject {
            put("decision", decision)
            put("nonce", nonce)
            if (remember) put("remember", true)
        }.toString()
        return post("/v1/code/sessions/${seg(id)}/approvals/${seg(key)}", jsonBody, ApprovalRequest.serializer())
    }

    suspend fun merge(sessionId: String): JsonObject = post("/v1/code/sessions/${seg(sessionId)}/merge", "{}", JsonObject.serializer())

    suspend fun extend(sessionId: String): JsonObject = post("/v1/code/sessions/${seg(sessionId)}/extend", "{}", JsonObject.serializer())

    /** The plan of a Plan / Task session with its documents (404 `code.plan_none` when it has none). */
    suspend fun plan(id: String): CodePlanResponse = get("/v1/code/sessions/${seg(id)}/plan", CodePlanResponse.serializer())

    /** The session board (SPEC §779): the whole board as the server sends it (404 `board.disabled` while it is off). */
    suspend fun board(id: String): JsonObject = get("/v1/code/sessions/${seg(id)}/board", JsonObject.serializer())

    /** The ops of the closed set, against revision [rev]; 409 `board.stale` = the board changed, reload. */
    suspend fun boardOps(id: String, rev: Int, ops: kotlinx.serialization.json.JsonArray): JsonObject =
        post("/v1/code/sessions/${seg(id)}/board/ops",
            kotlinx.serialization.json.buildJsonObject {
                put("rev", kotlinx.serialization.json.JsonPrimitive(rev))
                put("ops", ops)
            }.toString(), JsonObject.serializer())

    /** What a delegation of [card] to [to] would send, and what to confirm first (§779.6). Nothing is sent. */
    suspend fun boardPreview(id: String, card: String, to: String): JsonObject =
        get("/v1/code/sessions/${seg(id)}/board/preview?card=${seg(card)}&to=${seg(to)}", JsonObject.serializer())

    /** «Salva come…» (§779.7): [target] `task` or `project`; [preview] only lists what would be written. */
    suspend fun boardExport(id: String, target: String, preview: Boolean, confirmed: Boolean = false, projectId: String = ""): JsonObject =
        post("/v1/code/sessions/${seg(id)}/board/export",
            kotlinx.serialization.json.buildJsonObject {
                put("target", kotlinx.serialization.json.JsonPrimitive(target))
                put("preview", kotlinx.serialization.json.JsonPrimitive(preview))
                put("confirmed", kotlinx.serialization.json.JsonPrimitive(confirmed))
                if (projectId.isNotBlank()) put("project_id", kotlinx.serialization.json.JsonPrimitive(projectId))
            }.toString(), JsonObject.serializer())

    /** `approve` | `revise` (with [feedback]) | `reject` a proposed plan (SPEC §25.16). */
    suspend fun reviewPlan(id: String, action: String, feedback: String = ""): JsonObject =
        post("/v1/code/sessions/${seg(id)}/plan/review",
            BrainJson.encodeToString(CodePlanReviewRequest.serializer(), CodePlanReviewRequest(action, feedback)), JsonObject.serializer())

    /** Switch a running session to a different code mode (unified execution mode, SPEC §25). */
    suspend fun setCodeMode(id: String, codeMode: String, planTasks: Boolean? = null, openspecInit: Boolean? = null, confirmed: Boolean? = null, approvalId: String? = null): CodeModeResult =
        post("/v1/code/sessions/${seg(id)}/mode",
            BrainJson.encodeToString(CodeModeRequest.serializer(), CodeModeRequest(codeMode, planTasks, openspecInit, confirmed, approvalId)),
            CodeModeResult.serializer())

    /**
     * SPEC §125: change the model (and/or its reasoning) of a session between prompts.
     * 409 while it works or is closed, 422 `code.model`, 402 `code.budget_exceeded`.
     */
    suspend fun setModel(id: String, body: CodeModelChangeRequest): CodeSession =
        post("/v1/code/sessions/${seg(id)}/model", BrainJson.encodeToString(CodeModelChangeRequest.serializer(), body),
            CodeSession.serializer())

    /**
     * SPEC §193: the advisor of a session on or off, with its API model (the next run uses it).
     * 422 `code.advisor_model` (not an API model of yours), 402 `code.budget_exceeded`.
     */
    suspend fun setAdvisor(id: String, enabled: Boolean, model: String? = null): CodeAdvisor =
        post("/v1/code/sessions/${seg(id)}/advisor",
            BrainJson.encodeToString(CodeAdvisorRequest.serializer(), CodeAdvisorRequest(enabled, model)),
            CodeAdvisor.serializer())

    /** Switch a running session to a STRICTER session mode (legacy; use setCodeMode for new code_mode). */
    suspend fun setMode(id: String, sessionMode: String, openspecInit: Boolean? = null): CodeModeResult =
        post("/v1/code/sessions/${seg(id)}/mode",
            BrainJson.encodeToString(CodeSessionModeRequest.serializer(), CodeSessionModeRequest(sessionMode, openspecInit)), CodeModeResult.serializer())

    /** Switch the permission mode (SPEC §25.17) at any time; 422 `code.permission_confirm` without [confirmed] (legacy; use setCodeMode for new code_mode). */
    suspend fun setPermission(id: String, mode: String, confirmed: Boolean): CodePermissionResult =
        post("/v1/code/sessions/${seg(id)}/mode",
            BrainJson.encodeToString(CodePermissionRequest.serializer(), CodePermissionRequest(mode, if (confirmed) true else null)),
            CodePermissionResult.serializer())

    /** Request or revoke server access (SPEC §27.9): with [enable] true asks the phone for approval; false revokes at once. */
    suspend fun hostAccess(id: String, enable: Boolean, reason: String = ""): JsonObject {
        val jsonBody = buildJsonObject {
            put("enable", enable)
            if (enable && reason.isNotBlank()) put("reason", reason)
        }.toString()
        return post("/v1/code/sessions/${seg(id)}/host-access", jsonBody, JsonObject.serializer())
    }

    /** «Revoca internet» (SPEC §138.2): the exfiltration guard is back at once (no approval). */
    suspend fun revokeNet(id: String): JsonObject =
        post("/v1/code/sessions/${seg(id)}/net-access", buildJsonObject { put("enable", false) }.toString(), JsonObject.serializer())

    private fun seg(s: String) = s.encodeURLPathPart()

    private fun HttpRequestBuilder.auth() = bearerAuth(token)

    private suspend fun <T> get(path: String, ser: KSerializer<T>, block: HttpRequestBuilder.() -> Unit = {}): T =
        decode(call { http.get("$baseUrl$path") { auth(); block() } }, ser)

    private suspend fun <T> post(path: String, json: String, ser: KSerializer<T>): T =
        decode(call {
            http.post("$baseUrl$path") {
                auth()
                contentType(ContentType.Application.Json)
                setBody(json)
                // a check or a finish (commit, push) can take minutes on the server
                timeout { requestTimeoutMillis = 11 * 60_000L; socketTimeoutMillis = 11 * 60_000L }
            }
        }, ser)

    private suspend fun call(block: suspend () -> HttpResponse): HttpResponse {
        val resp = try {
            block()
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            throw BrainApiException(0, "network", e.message ?: e::class.simpleName ?: "network error", e)
        }
        check(resp)
        return resp
    }

    private suspend fun check(resp: HttpResponse) {
        if (resp.status.isSuccess()) return
        val text = runCatching { resp.bodyAsText() }.getOrDefault("")
        val detail = runCatching { BrainJson.decodeFromString(ApiErrorBody.serializer(), text).error }.getOrNull()
        throw BrainApiException(
            status = resp.status.value,
            code = detail?.code ?: "http_${resp.status.value}",
            message = detail?.message ?: text.take(200).ifBlank { resp.status.description },
        )
    }

    private suspend fun <T> decode(resp: HttpResponse, ser: KSerializer<T>): T {
        val text = resp.bodyAsText()
        return try {
            BrainJson.decodeFromString(ser, text)
        } catch (e: Exception) {
            throw BrainApiException(resp.status.value, "decode", "Unexpected response format: ${e.message}", e)
        }
    }
}

/** The id of a file the agent shared (SPEC §137). */
private val SHARED_FILE_ID = Regex("^[0-9a-f]{12}$")

/** Line-by-line Server-Sent Events parser: `data:` lines joined, a blank line ends an event, `:` comments are pings. */
class SseParser {
    sealed interface Out
    data object Ping : Out
    data class Event(val id: String?, val data: String, val event: String? = null) : Out

    private var id: String? = null
    private var event: String? = null
    private val data = StringBuilder()
    private var hasData = false

    /** Feed one line (without the newline); an [Out] when it completes something. */
    fun line(raw: String): Out? {
        val line = raw.removeSuffix("\r")
        if (line.isEmpty()) {
            if (!hasData) { id = null; event = null; return null }
            val ev = Event(id, data.toString(), event)
            data.clear(); hasData = false; id = null; event = null
            return ev
        }
        if (line.startsWith(":")) return if (line.startsWith(": ping")) Ping else null
        val field = line.substringBefore(':')
        val value = line.substringAfter(':', "").removePrefix(" ")
        when (field) {
            "data" -> { if (hasData) data.append('\n'); data.append(value); hasData = true }
            "id" -> id = value
            "event" -> event = value
        }
        return null
    }
}
