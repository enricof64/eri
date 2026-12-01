// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.net

import io.github.enricof64.eri.shared.history.AgentList
import io.github.enricof64.eri.shared.history.ChatAgent
import io.github.enricof64.eri.shared.history.CodeForkCleanup
import io.github.enricof64.eri.shared.history.CodeForkCleanupRequest
import io.github.enricof64.eri.shared.history.CodeForkList
import io.github.enricof64.eri.shared.history.ForkGraph
import io.github.enricof64.eri.shared.model.ApiErrorBody
import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.shared.model.Integrations
import io.github.enricof64.eri.shared.model.IntegrationsParser
import io.github.enricof64.eri.shared.spaces.SpaceRules
import io.github.enricof64.eri.shared.work.ActivityItem
import io.github.enricof64.eri.shared.work.ArchitectureView
import io.github.enricof64.eri.shared.work.BudgetLimitsDraft
import io.github.enricof64.eri.shared.work.BudgetView
import io.github.enricof64.eri.shared.work.EriStart
import io.github.enricof64.eri.shared.work.EriStatus
import io.github.enricof64.eri.shared.work.FolderBrowse
import io.github.enricof64.eri.shared.work.Goal
import io.github.enricof64.eri.shared.work.GoalDraft
import io.github.enricof64.eri.shared.work.GoalList
import io.github.enricof64.eri.shared.work.HeldComments
import io.github.enricof64.eri.shared.work.HubProject
import io.github.enricof64.eri.shared.work.LinkCheck
import io.github.enricof64.eri.shared.work.MyWork
import io.github.enricof64.eri.shared.work.ProjectActivity
import io.github.enricof64.eri.shared.work.ProjectCode
import io.github.enricof64.eri.shared.work.ProjectHub
import io.github.enricof64.eri.shared.work.ProjectLink
import io.github.enricof64.eri.shared.work.ProjectStatus
import io.github.enricof64.eri.shared.work.Routine
import io.github.enricof64.eri.shared.work.RoutineDraft
import io.github.enricof64.eri.shared.work.RoutineList
import io.github.enricof64.eri.shared.work.Ticket
import io.github.enricof64.eri.shared.work.TicketAttachment
import io.github.enricof64.eri.shared.work.TicketComment
import io.github.enricof64.eri.shared.work.TicketDraft
import io.github.enricof64.eri.shared.work.TicketList
import io.github.enricof64.eri.shared.work.TrackerStatus
import io.github.enricof64.eri.shared.work.WebhookStatus
import io.github.enricof64.eri.shared.work.Workflow
import io.ktor.client.HttpClient
import io.ktor.client.request.HttpRequestBuilder
import io.ktor.client.request.bearerAuth
import io.ktor.client.request.delete
import io.ktor.client.request.forms.formData
import io.ktor.client.request.forms.submitFormWithBinaryData
import io.ktor.client.request.get
import io.ktor.client.request.header
import io.ktor.client.request.parameter
import io.ktor.client.request.patch
import io.ktor.client.request.post
import io.ktor.client.request.put
import io.ktor.client.request.setBody
import io.ktor.client.statement.HttpResponse
import io.ktor.client.statement.bodyAsBytes
import io.ktor.client.statement.bodyAsText
import io.ktor.http.ContentType
import io.ktor.http.Headers
import io.ktor.http.HttpHeaders
import io.ktor.http.contentType
import io.ktor.http.encodeURLPathPart
import io.ktor.http.isSuccess
import kotlinx.coroutines.CancellationException
import kotlinx.serialization.KSerializer
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject

/**
 * The Lavoro shell's data for ONE profile and ONE work space (SPEC §77).
 *
 * Two doors, both as the person:
 * - the gateway (`/v1/app/spaces/{sid}/tickets…`, `/v1/app/me/work`, docs,
 *   links, held comments): the space is in the path, never a header;
 * - the hub (`…/projects/{pid}/hub`, `/code`, `/links/check`, `/tracker`)
 *   and the attachments (`…/tickets/{ref}/attachments`, `…/attachments/{aid}`):
 *   brain-assist wants the request IN that space, so these carry
 *   `X-Brain-Space` explicitly (the client's own header rule leaves the
 *   `/v1/app/spaces` paths alone).
 */
class WorkApi(
    serverUrl: String,
    private val token: String,
    private val http: HttpClient,
    val spaceId: String,
) {
    val baseUrl: String = normalizeServerUrl(serverUrl)

    init {
        require(SpaceRules.isWorkId(spaceId)) { "not a work space" }
    }

    private val sp get() = "/v1/app/spaces/${seg(spaceId)}"

    // ── «my work» and tickets ──────────────────────────────────────────────
    suspend fun myWork(): MyWork = get("/v1/app/me/work", MyWork.serializer())

    suspend fun integrations(): Integrations = IntegrationsParser.parse(decode(call {
        http.get("$baseUrl/v1/integrations") { auth(); space() }
    }, kotlinx.serialization.json.JsonObject.serializer()))

    suspend fun agents(): List<ChatAgent> = decode(call { http.get("$baseUrl/v1/agents") { auth(); space(); parameter("archived", false) } },
        AgentList.serializer()).results

    suspend fun tickets(
        project: String? = null,
        assignee: String? = null,
        open: Boolean? = true,
        q: String? = null,
        limit: Int = 100,
    ): TicketList = decode(call {
        http.get("$baseUrl$sp/tickets") {
            auth()
            project?.let { parameter("project", it) }
            assignee?.let { parameter("assignee", it) }
            open?.let { parameter("open", it.toString()) }
            q?.takeIf { it.isNotBlank() }?.let { parameter("q", it) }
            parameter("limit", limit)
        }
    }, TicketList.serializer())

    suspend fun ticket(ref: String): Ticket = get("$sp/tickets/${seg(ref)}", Ticket.serializer())

    /** [idempotencyKey]: a retried create returns the first ticket (SPEC §58.3). */
    suspend fun create(projectId: String, draft: TicketDraft, idempotencyKey: String): Ticket =
        send("$sp/projects/${seg(projectId)}/tickets", Verb.POST, encode(draft), Ticket.serializer()) {
            header("Idempotency-Key", idempotencyKey)
        }

    /** A versioned edit: a stale [TicketDraft.version] is `409 tickets.conflict`. */
    suspend fun update(ref: String, draft: TicketDraft): Ticket {
        val v = requireNotNull(draft.version) { "version required" }
        return send("$sp/tickets/${seg(ref)}", Verb.PATCH, encode(draft), Ticket.serializer()) {
            header("If-Match", v.toString())
        }
    }

    /** Clears the assignee (a [TicketDraft] drops nulls, so this one is spelled out). */
    suspend fun unassign(ref: String, version: Int): Ticket {
        val body = buildJsonObject {
            put("assignee", kotlinx.serialization.json.JsonNull)
            put("version", JsonPrimitive(version))
        }.toString()
        return send("$sp/tickets/${seg(ref)}", Verb.PATCH, body, Ticket.serializer()) { header("If-Match", version.toString()) }
    }

    suspend fun transition(ref: String, status: String, version: Int?): Ticket {
        val body = buildJsonObject {
            put("status", JsonPrimitive(status))
            version?.let { put("version", JsonPrimitive(it)) }
        }.toString()
        return send("$sp/tickets/${seg(ref)}/transition", Verb.POST, body, Ticket.serializer())
    }

    suspend fun comment(ref: String, body: String): TicketComment =
        send("$sp/tickets/${seg(ref)}/comments", Verb.POST,
            buildJsonObject { put("body", JsonPrimitive(body)) }.toString(), TicketComment.serializer())

    // ── attachments (SPEC §61.2, §84): bytes in brain-assist, in the space ──
    /**
     * Uploads one file to the ticket, or to the person's own comment
     * [commentId]. The server reads the type from the bytes; [mime] is a hint.
     */
    suspend fun upload(ref: String, bytes: ByteArray, name: String, mime: String, commentId: String? = null): TicketAttachment =
        decode(call {
            http.submitFormWithBinaryData(
                url = "$baseUrl$sp/tickets/${seg(ref)}/attachments",
                formData = formData {
                    append("file", bytes, Headers.build {
                        append(HttpHeaders.ContentType, mime.ifBlank { "application/octet-stream" })
                        append(HttpHeaders.ContentDisposition, "filename=\"${name.replace("\"", "").replace("\n", " ").replace("\r", " ")}\"")
                    })
                    commentId?.let { append("comment_id", it) }
                },
            ) { auth(); space() }
        }, TicketAttachment.serializer())

    /** The bytes of an attachment; [inline] asks for an image as an image (thumbnails, the full view). */
    suspend fun attachment(id: String, inline: Boolean = false): ByteArray =
        call {
            http.get("$baseUrl$sp/attachments/${seg(id)}") {
                auth(); space()
                if (inline) parameter("inline", "1")
            }
        }.bodyAsBytes()

    /** The uploader (with `tickets.write`), or an owner/admin. */
    suspend fun deleteAttachment(id: String) {
        call { http.delete("$baseUrl$sp/attachments/${seg(id)}") { auth(); space() } }
    }

    // ── ERI on a ticket (SPEC §85): brain-assist, IN the space (ERI Code's rules) ──
    suspend fun eri(ref: String): EriStatus = get("$sp/tickets/${seg(ref)}/eri", EriStatus.serializer(), inSpace = true)

    /** «Prepara un piano» ([plan] = true) or «Fai lavorare ERI»; the session already on it when there is one. */
    /** [force]: «Avvia comunque» after a `board.blocked_by` refusal (SPEC §778.4) — a deliberate second tap. */
    suspend fun startEri(ref: String, plan: Boolean, force: Boolean = false): EriStart =
        send("$sp/tickets/${seg(ref)}/eri", Verb.POST,
            buildJsonObject {
                put("plan", JsonPrimitive(plan))
                if (force) put("force", JsonPrimitive(true))
            }.toString(), EriStart.serializer()) { space() }

    // ── ERI Board (SPEC §778): the project board, as JSON text ───────────────────────────────
    // The board contract is parsed by :core:kanban, which this module does not depend on: the screen's adapter
    // decodes these. 409/422 keep their `code` in [BrainApiException].
    /** `GET …/projects/{pid}/board`; [since] = the previous answer's `rev` (only what changed). */
    suspend fun boardJson(projectId: String, since: String? = null, assignee: String? = null, query: String? = null): String =
        call {
            http.get("$baseUrl$sp/projects/${seg(projectId)}/board") {
                auth()
                since?.let { parameter("since", it) }
                assignee?.let { parameter("assignee", it) }
                query?.takeIf { it.isNotBlank() }?.let { parameter("q", it) }
            }
        }.bodyAsText()

    /** `POST …/tickets/{ref}/move`: the status and the place in the column, in one call. Never starts an agent. */
    suspend fun moveJson(ref: String, status: String, before: String?, version: Int?): String =
        decode(call {
            http.post("$baseUrl$sp/tickets/${seg(ref)}/move") {
                auth(); contentType(ContentType.Application.Json)
                setBody(buildJsonObject {
                    put("status", JsonPrimitive(status))
                    before?.let { put("before", JsonPrimitive(it)) }
                    version?.let { put("version", JsonPrimitive(it)) }
                }.toString())
            }
        }, kotlinx.serialization.json.JsonObject.serializer()).toString()

    /** «Esegui il piano»: approves the proposed plan of the ticket's session. */
    suspend fun executePlan(ref: String) {
        send("$sp/tickets/${seg(ref)}/eri/execute", Verb.POST, "{}", kotlinx.serialization.json.JsonObject.serializer()) { space() }
    }

    /** «Chiudi con PR»: [pr] is a number or a link of the project's repository. */
    suspend fun closeWithPr(ref: String, pr: String, status: String? = null): Ticket =
        send("$sp/tickets/${seg(ref)}/close-with-pr", Verb.POST, buildJsonObject {
            put("pr", JsonPrimitive(pr))
            status?.let { put("status", JsonPrimitive(it)) }
        }.toString(), Ticket.serializer()) { space() }

    suspend fun workflow(projectId: String): Workflow = get("$sp/projects/${seg(projectId)}/workflow", Workflow.serializer())

    // ── the project page ───────────────────────────────────────────────────
    suspend fun hub(projectId: String): ProjectHub = get("$sp/projects/${seg(projectId)}/hub", ProjectHub.serializer(), inSpace = true)

    suspend fun code(projectId: String): ProjectCode = get("$sp/projects/${seg(projectId)}/code", ProjectCode.serializer(), inSpace = true)

    suspend fun projectStatus(projectId: String): ProjectStatus = get("$sp/projects/${seg(projectId)}/status", ProjectStatus.serializer(), inSpace = true)

    suspend fun refreshProjectStatus(projectId: String): ProjectStatus =
        send("$sp/projects/${seg(projectId)}/status/refresh", Verb.POST, "{}", ProjectStatus.serializer()) { space() }

    suspend fun projectActivity(projectId: String, before: String? = null, limit: Int = 30): ProjectActivity = decode(call {
        http.get("$baseUrl$sp/projects/${seg(projectId)}/activity") {
            auth(); space(); parameter("limit", limit)
            before?.takeIf { it.isNotBlank() }?.let { parameter("before", it) }
        }
    }, ProjectActivity.serializer())

    /** SPEC §86: the local forks of the project's repo (code permission), in the space. */
    suspend fun forks(projectId: String): CodeForkList =
        get("$sp/projects/${seg(projectId)}/forks", CodeForkList.serializer(), inSpace = true)

    /** SPEC §87: the fork graph of the project's repo, laid out by the server ([include] = states). */
    suspend fun forksGraph(projectId: String, include: List<String> = listOf("active", "abandoned"), limit: Int = 300): ForkGraph =
        decode(call {
            http.get("$baseUrl$sp/projects/${seg(projectId)}/forks/graph") {
                auth(); space(); parameter("include", include.joinToString(",")); parameter("limit", limit)
            }
        }, ForkGraph.serializer())

    /** SPEC §86: remove the merged, clean forks ([paths] empty = all); a space owner/admin. */
    suspend fun cleanForks(projectId: String, paths: List<String> = emptyList()): CodeForkCleanup =
        send("$sp/projects/${seg(projectId)}/forks/cleanup", Verb.POST,
            BrainJson.encodeToString(CodeForkCleanupRequest.serializer(),
                CodeForkCleanupRequest(null, paths)),
            CodeForkCleanup.serializer()) { space() }

    suspend fun checkLink(projectId: String, kind: String, ref: String): LinkCheck = decode(call {
        http.get("$baseUrl$sp/projects/${seg(projectId)}/links/check") {
            auth(); space(); parameter("kind", kind); parameter("ref", ref)
        }
    }, LinkCheck.serializer())

    suspend fun browseLinks(projectId: String, kind: String, path: String): FolderBrowse = decode(call {
        http.get("$baseUrl$sp/projects/${seg(projectId)}/links/browse") {
            auth(); space(); parameter("kind", kind); parameter("path", path)
        }
    }, FolderBrowse.serializer())

    suspend fun addLink(projectId: String, kind: String, ref: String): ProjectLink =
        send("$sp/projects/${seg(projectId)}/links", Verb.POST,
            buildJsonObject { put("kind", JsonPrimitive(kind)); put("ref", JsonPrimitive(ref)) }.toString(), ProjectLink.serializer())

    suspend fun tracker(projectId: String): TrackerStatus =
        get("$sp/projects/${seg(projectId)}/tracker", TrackerStatus.serializer(), inSpace = true)

    suspend fun webhook(projectId: String): WebhookStatus =
        get("$sp/projects/${seg(projectId)}/tracker/webhook", WebhookStatus.serializer(), inSpace = true)

    suspend fun architecture(projectId: String, level: String = "services"): ArchitectureView =
        decode(call {
            http.get("$baseUrl$sp/projects/${seg(projectId)}/architecture") {
                auth(); space(); parameter("level", level)
            }
        }, ArchitectureView.serializer())

    suspend fun architectureHtml(projectId: String, level: String = "services", dark: Boolean = false, lang: String = "it"): String =
        call {
            http.get("$baseUrl$sp/projects/${seg(projectId)}/architecture/render") {
                auth(); space(); parameter("level", level); parameter("theme", if (dark) "dark" else "light"); parameter("lang", lang)
            }
        }.bodyAsText()

    suspend fun setProjectColor(projectId: String, color: String?): HubProject =
        send("$sp/projects/${seg(projectId)}", Verb.PATCH,
            buildJsonObject { put("color", JsonPrimitive(color ?: "")) }.toString(), HubProject.serializer())

    suspend fun mergeSession(sessionId: String): kotlinx.serialization.json.JsonObject =
        decode(call {
            http.post("$baseUrl/v1/code/sessions/${seg(sessionId)}/merge") {
                auth(); space(); contentType(ContentType.Application.Json); setBody("{}")
            }
        }, kotlinx.serialization.json.JsonObject.serializer())

    // ── agent comments waiting for a person (SPEC §69) ──────────────────────
    suspend fun held(): HeldComments = get("$sp/sync/held", HeldComments.serializer())

    suspend fun publish(commentId: String) {
        call { http.post("$baseUrl$sp/sync/comments/${seg(commentId)}/publish") { auth() } }
    }

    // ── Goals (SPEC §106) ──────────────────────────────────────────────────
    suspend fun goals(projectId: String): GoalList = get("$sp/projects/${seg(projectId)}/goals", GoalList.serializer())

    suspend fun createGoal(projectId: String, draft: GoalDraft): Goal =
        send("$sp/projects/${seg(projectId)}/goals", Verb.POST, encode(draft), Goal.serializer())

    suspend fun updateGoal(projectId: String, goalId: String, json: String): Goal =
        send("$sp/projects/${seg(projectId)}/goals/${seg(goalId)}", Verb.PATCH, json, Goal.serializer())

    suspend fun deleteGoal(projectId: String, goalId: String) {
        call { http.delete("$baseUrl$sp/projects/${seg(projectId)}/goals/${seg(goalId)}") { auth() } }
    }

    suspend fun setTicketGoal(ref: String, goalId: String?, version: Int): Ticket {
        val body = buildJsonObject {
            put("goal_id", goalId?.let { JsonPrimitive(it) } ?: kotlinx.serialization.json.JsonNull)
            put("version", JsonPrimitive(version))
        }.toString()
        return send("$sp/tickets/${seg(ref)}", Verb.PATCH, body, Ticket.serializer()) { header("If-Match", version.toString()) }
    }

    // ── Routines (SPEC §106) ───────────────────────────────────────────────
    suspend fun routines(projectId: String): RoutineList = get("$sp/projects/${seg(projectId)}/routines", RoutineList.serializer(), inSpace = true)

    suspend fun createRoutine(projectId: String, draft: RoutineDraft): Routine =
        send("$sp/projects/${seg(projectId)}/routines", Verb.POST, encode(draft), Routine.serializer()) { space() }

    suspend fun updateRoutine(projectId: String, routineId: String, draft: RoutineDraft): Routine =
        send("$sp/projects/${seg(projectId)}/routines/${seg(routineId)}", Verb.PATCH, encode(draft), Routine.serializer()) { space() }

    suspend fun deleteRoutine(projectId: String, routineId: String) {
        call { http.delete("$baseUrl$sp/projects/${seg(projectId)}/routines/${seg(routineId)}") { auth(); space() } }
    }

    suspend fun runRoutine(projectId: String, routineId: String) {
        call { http.post("$baseUrl$sp/projects/${seg(projectId)}/routines/${seg(routineId)}/run") { auth(); space(); contentType(ContentType.Application.Json); setBody("{}") } }
    }

    // ── Budget (SPEC §106) ─────────────────────────────────────────────────
    suspend fun budget(projectId: String): BudgetView = get("$sp/projects/${seg(projectId)}/budget", BudgetView.serializer(), inSpace = true)

    suspend fun setBudget(projectId: String, draft: BudgetLimitsDraft): BudgetView =
        send("$sp/projects/${seg(projectId)}/budget", Verb.PUT, encode(draft), BudgetView.serializer()) { space() }

    suspend fun overrideBudget(projectId: String): BudgetView =
        send("$sp/projects/${seg(projectId)}/budget/override", Verb.POST, "{}", BudgetView.serializer()) { space() }

    private enum class Verb { POST, PATCH, PUT }

    private fun seg(s: String) = s.encodeURLPathPart()

    private fun HttpRequestBuilder.auth() = bearerAuth(token)

    private fun HttpRequestBuilder.space() = header(SpaceRules.HEADER, spaceId)

    // BrainJson drops nulls (explicitNulls = false): a PATCH carries only what the person changed
    private fun encode(d: TicketDraft) = BrainJson.encodeToString(TicketDraft.serializer(), d)
    private fun encode(d: GoalDraft) = BrainJson.encodeToString(GoalDraft.serializer(), d)
    private fun encode(d: RoutineDraft) = BrainJson.encodeToString(RoutineDraft.serializer(), d)
    private fun encode(d: BudgetLimitsDraft) = BrainJson.encodeToString(BudgetLimitsDraft.serializer(), d)

    private suspend fun <T> get(path: String, ser: KSerializer<T>, inSpace: Boolean = false): T =
        decode(call { http.get("$baseUrl$path") { auth(); if (inSpace) space() } }, ser)

    private suspend fun <T> send(path: String, verb: Verb, json: String, ser: KSerializer<T>, extra: HttpRequestBuilder.() -> Unit = {}): T {
        val block: HttpRequestBuilder.() -> Unit = {
            auth()
            contentType(ContentType.Application.Json)
            setBody(json)
            extra()
        }
        return decode(call {
            when (verb) {
                Verb.POST -> http.post("$baseUrl$path", block)
                Verb.PATCH -> http.patch("$baseUrl$path", block)
                Verb.PUT -> http.put("$baseUrl$path", block)
            }
        }, ser)
    }

    @Suppress("unused")
    private suspend fun del(path: String) { call { http.delete("$baseUrl$path") { auth() } } }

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
                code = detail?.code ?: resp.headers["X-Error-Code"] ?: "http_${resp.status.value}",
                message = detail?.message ?: text.take(200).ifBlank { resp.status.description },
            )
        }
        return resp
    }

    private suspend fun <T> decode(resp: HttpResponse, ser: KSerializer<T>): T {
        val text = resp.bodyAsText()
        if (text.isBlank()) return BrainJson.decodeFromString(ser, "{}")
        return try {
            BrainJson.decodeFromString(ser, text)
        } catch (e: Exception) {
            throw BrainApiException(resp.status.value, "decode", "Unexpected response format: ${e.message}", e)
        }
    }
}
