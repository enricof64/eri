// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.net

import io.github.enricof64.eri.shared.automation.AuthChange
import io.github.enricof64.eri.shared.automation.AutomationList
import io.github.enricof64.eri.shared.automation.McpAgentDraft
import io.github.enricof64.eri.shared.automation.McpTemplateList
import io.github.enricof64.eri.shared.automation.McpOverview
import io.github.enricof64.eri.shared.automation.McpProbe
import io.github.enricof64.eri.shared.automation.McpProbeIn
import io.github.enricof64.eri.shared.automation.McpServer
import io.github.enricof64.eri.shared.automation.McpServerCreate
import io.github.enricof64.eri.shared.automation.McpServerList
import io.github.enricof64.eri.shared.automation.McpServerPatch
import io.github.enricof64.eri.shared.automation.McpTool
import io.github.enricof64.eri.shared.automation.McpToolList
import io.github.enricof64.eri.shared.automation.McpToolSetting
import io.github.enricof64.eri.shared.automation.Schedule
import io.github.enricof64.eri.shared.automation.ScheduleCreate
import io.github.enricof64.eri.shared.automation.ScheduleList
import io.github.enricof64.eri.shared.automation.SchedulePatch
import io.github.enricof64.eri.shared.automation.SchedulePreview
import io.github.enricof64.eri.shared.automation.SchedulePreviewIn
import io.github.enricof64.eri.shared.automation.ScheduleRun
import io.github.enricof64.eri.shared.automation.ScheduleRunList
import io.github.enricof64.eri.shared.automation.ScheduleRunNow
import io.github.enricof64.eri.shared.automation.ScheduleSpec
import io.github.enricof64.eri.shared.model.ApiErrorBody
import io.github.enricof64.eri.shared.model.BrainJson
import io.ktor.client.HttpClient
import io.ktor.client.request.HttpRequestBuilder
import io.ktor.client.request.bearerAuth
import io.ktor.client.request.delete
import io.ktor.client.request.get
import io.ktor.client.request.parameter
import io.ktor.client.request.patch
import io.ktor.client.request.post
import io.ktor.client.request.setBody
import io.ktor.client.statement.HttpResponse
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

/**
 * Client of the connected MCP servers (`/v1/mcp`) and of the scheduled tasks
 * (`/v1/schedules`) for ONE profile. Same host, token and error handling
 * ([BrainApiException]) as [BrainApi] and [HistoryApi].
 */
class AutomationApi(
    serverUrl: String,
    private val token: String,
    private val http: HttpClient,
) {
    val baseUrl: String = normalizeServerUrl(serverUrl)

    // ── MCP ─────────────────────────────────────────────────────────────────
    suspend fun mcpOverview(): McpOverview = getJson("/v1/mcp", McpOverview.serializer())

    suspend fun mcpServers(): McpServerList = getJson("/v1/mcp/servers", McpServerList.serializer())

    suspend fun createMcpServer(body: McpServerCreate): McpServer =
        send("/v1/mcp/servers", Verb.POST, BrainJson.encodeToString(McpServerCreate.serializer(), body), McpServer.serializer())

    suspend fun patchMcpServer(id: String, patch: McpServerPatch): McpServer =
        send("/v1/mcp/servers/${seg(id)}", Verb.PATCH, mcpPatchBody(patch).toString(), McpServer.serializer())

    suspend fun deleteMcpServer(id: String) {
        call { http.delete("$baseUrl/v1/mcp/servers/${seg(id)}") { auth() } }
    }

    suspend fun mcpTools(id: String, refresh: Boolean = false): McpToolList =
        getJson("/v1/mcp/servers/${seg(id)}/tools", McpToolList.serializer()) { if (refresh) parameter("refresh", true) }

    suspend fun patchMcpTool(id: String, tool: String, setting: McpToolSetting): McpTool =
        send("/v1/mcp/servers/${seg(id)}/tools/${seg(tool)}", Verb.PATCH,
            BrainJson.encodeToString(McpToolSetting.serializer(), setting), McpTool.serializer())

    suspend fun testMcpServer(id: String): McpProbe =
        send("/v1/mcp/servers/${seg(id)}/test", Verb.POST, "{}", McpProbe.serializer())

    /** Try a server before saving it (nothing is stored on the server). */
    suspend fun probeMcp(body: McpProbeIn): McpProbe =
        send("/v1/mcp/test", Verb.POST, BrainJson.encodeToString(McpProbeIn.serializer(), body), McpProbe.serializer())

    // ── tool-source templates (Agent Studio, SPEC §19.8) ───────────────────

    /** Ready-made tool servers, labels in [lang]. */
    suspend fun mcpTemplates(lang: String): McpTemplateList =
        getJson("/v1/mcp/templates", McpTemplateList.serializer()) { parameter("lang", lang) }

    /** Connects with the filled template and counts its tools (nothing stored). */
    suspend fun testTemplate(id: String, values: Map<String, String>): McpProbe =
        send("/v1/mcp/templates/${seg(id)}/test", Verb.POST, templateBody(values).toString(), McpProbe.serializer())

    /** Adds the server of a template (new servers: agents only unless [offerToEri]). */
    suspend fun addFromTemplate(
        id: String,
        values: Map<String, String>,
        name: String? = null,
        owner: String? = null,
        offerToEri: Boolean? = null,
    ): McpServer = send("/v1/mcp/templates/${seg(id)}", Verb.POST,
        templateBody(values, name, owner, offerToEri).toString(), McpServer.serializer())

    /** «Crea agente» from a server: a packaged preset id, or a pre-filled agent (nothing is created). */
    suspend fun agentDraft(serverId: String, lang: String): McpAgentDraft =
        getJson("/v1/mcp/servers/${seg(serverId)}/agent-draft", McpAgentDraft.serializer()) { parameter("lang", lang) }

    // ── schedules ───────────────────────────────────────────────────────────
    suspend fun schedules(): ScheduleList = getJson("/v1/schedules", ScheduleList.serializer())

    suspend fun schedule(id: String): Schedule = getJson("/v1/schedules/${seg(id)}", Schedule.serializer())

    suspend fun createSchedule(body: ScheduleCreate): Schedule =
        send("/v1/schedules", Verb.POST, BrainJson.encodeToString(ScheduleCreate.serializer(), body), Schedule.serializer())

    suspend fun patchSchedule(id: String, patch: SchedulePatch): Schedule =
        send("/v1/schedules/${seg(id)}", Verb.PATCH, BrainJson.encodeToString(SchedulePatch.serializer(), patch), Schedule.serializer())

    suspend fun deleteSchedule(id: String) {
        call { http.delete("$baseUrl/v1/schedules/${seg(id)}") { auth() } }
    }

    suspend fun previewSchedule(spec: ScheduleSpec, count: Int = 5): SchedulePreview =
        send("/v1/schedules/preview", Verb.POST,
            BrainJson.encodeToString(SchedulePreviewIn.serializer(), SchedulePreviewIn(spec, count)), SchedulePreview.serializer())

    suspend fun runScheduleNow(id: String): ScheduleRunNow =
        send("/v1/schedules/${seg(id)}/run", Verb.POST, "{}", ScheduleRunNow.serializer())

    suspend fun scheduleRuns(id: String, limit: Int = 20): List<ScheduleRun> =
        getJson("/v1/schedules/${seg(id)}/runs", ScheduleRunList.serializer()) { parameter("limit", limit) }.runs

    /**
     * SPEC §876.1: every recurring or proactive job of the person in one list. Null when the server has the list switched
     * off (404 `automations.off`) or does not know the route yet (an older server): the screen then shows only the tasks.
     */
    suspend fun automations(): AutomationList? = try {
        getJson("/v1/automations", AutomationList.serializer())
    } catch (e: BrainApiException) {
        if (e.status == 404 || e.code == "automations.off" || e.code == "automations.forbidden") null else throw e
    }

    // ── mechanics (same as HistoryApi) ──────────────────────────────────────
    private enum class Verb { POST, PATCH }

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
        /** Body of a template test/add: the values (a secret travels only here, once). */
        fun templateBody(
            values: Map<String, String>,
            name: String? = null,
            owner: String? = null,
            offerToEri: Boolean? = null,
        ): JsonObject = buildJsonObject {
            put("values", buildJsonObject { values.forEach { (k, v) -> put(k, JsonPrimitive(v)) } })
            name?.takeIf { it.isNotBlank() }?.let { put("name", JsonPrimitive(it.trim())) }
            owner?.let { put("owner", JsonPrimitive(it)) }
            offerToEri?.let { put("offer_to_eri", JsonPrimitive(it)) }
        }

        /**
         * PATCH body of a server with only the fields that change. The secret
         * is write-only: `auth: null` removes it, `auth: {header, value}` sets it,
         * absent leaves it as it is.
         */
        fun mcpPatchBody(p: McpServerPatch): JsonObject = buildJsonObject {
            p.name?.let { put("name", JsonPrimitive(it)) }
            p.url?.let { put("url", JsonPrimitive(it)) }
            p.transport?.let { put("transport", JsonPrimitive(it)) }
            p.enabled?.let { put("enabled", JsonPrimitive(it)) }
            p.offerToEri?.let { put("offer_to_eri", JsonPrimitive(it)) }
            p.timeoutS?.let { put("timeout_s", JsonPrimitive(it)) }
            when (val a = p.auth) {
                AuthChange.Remove -> put("auth", JsonNull)
                is AuthChange.Set -> put("auth", buildJsonObject {
                    put("header", JsonPrimitive(a.header))
                    put("value", JsonPrimitive(a.value))
                })
                null -> Unit
            }
        }
    }
}
