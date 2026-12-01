// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.net

import io.github.enricof64.eri.shared.history.AgentCatalogue
import io.github.enricof64.eri.shared.history.AgentHome
import io.github.enricof64.eri.shared.history.AgentRoster
import io.github.enricof64.eri.shared.history.AgentList
import io.github.enricof64.eri.shared.history.AgentProposal
import io.github.enricof64.eri.shared.history.AgentProposalList
import io.github.enricof64.eri.shared.history.ProposalSummary
import io.github.enricof64.eri.shared.history.AgentTemplates
import io.github.enricof64.eri.shared.history.AgentVersion
import io.github.enricof64.eri.shared.history.AgentVersionList
import io.github.enricof64.eri.shared.history.InstructionsRequest
import io.github.enricof64.eri.shared.history.InstructionsResult
import io.github.enricof64.eri.shared.history.AgentWrite
import io.github.enricof64.eri.shared.history.ChatAgent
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
import io.ktor.client.request.put
import io.ktor.client.request.setBody
import io.ktor.client.statement.HttpResponse
import io.ktor.client.statement.bodyAsText
import io.ktor.http.ContentType
import io.ktor.http.contentType
import io.ktor.http.encodeURLPathPart
import io.ktor.http.isSuccess
import kotlinx.coroutines.CancellationException
import kotlinx.serialization.KSerializer
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.jsonObject

/**
 * Client of the custom agents (`/v1/agents`, SPEC §17) for ONE profile. Same
 * host, token and error handling ([BrainApiException]) as [HistoryApi].
 */
class AgentsApi(
    serverUrl: String,
    private val token: String,
    private val http: HttpClient,
) {
    val baseUrl: String = normalizeServerUrl(serverUrl)

    /** Agents the user can pick: own, of shared accounts, published to everyone. */
    suspend fun list(): List<ChatAgent> = decode(call { http.get("$baseUrl/v1/agents") { auth(); parameter("archived", false) } },
        AgentList.serializer()).results

    /** Tools (checklist) and models the editor offers. */
    suspend fun catalogue(): AgentCatalogue = decode(call { http.get("$baseUrl/v1/agents/tools") { auth() } }, AgentCatalogue.serializer())

    suspend fun create(body: AgentWrite): ChatAgent =
        decode(call { http.post("$baseUrl/v1/agents") { json(body(body, create = true)) } }, ChatAgent.serializer())

    suspend fun update(id: String, body: AgentWrite): ChatAgent =
        decode(call { http.patch("$baseUrl/v1/agents/${id.encodeURLPathPart()}") { json(body(body, create = false)) } }, ChatAgent.serializer())

    /** SPEC §447: the people to choose and the state of the agent's services (administrator only: 403 otherwise). [sharedWith] null = not `people`. */
    suspend fun sharePlan(tools: List<String>?, sharedWith: List<String>?): io.github.enricof64.eri.shared.history.SharePlan =
        decode(call { http.post("$baseUrl/v1/agents/share-plan") { json(sharePlanBody(tools, sharedWith)) } },
            io.github.enricof64.eri.shared.history.SharePlan.serializer())

    suspend fun delete(id: String) {
        call { http.delete("$baseUrl/v1/agents/${id.encodeURLPathPart()}") { auth() } }
    }

    /** Hides/shows the agent in THIS user's gallery only (SPEC §17.6). */
    suspend fun setHidden(id: String, hidden: Boolean): ChatAgent =
        decode(call { http.put("$baseUrl/v1/agents/${id.encodeURLPathPart()}/prefs") {
            json(buildJsonObject { put("hidden", JsonPrimitive(hidden)) })
        } }, ChatAgent.serializer())

    /** Moves the agent to the top of the user's «Recent» (picked before the first message). */
    suspend fun markUsed(id: String): ChatAgent =
        decode(call { http.post("$baseUrl/v1/agents/${id.encodeURLPathPart()}/used") { auth() } }, ChatAgent.serializer())

    /** A private, editable copy owned by the user (or a shared account it belongs to). */
    suspend fun duplicate(id: String, name: String?, owner: String? = null): ChatAgent =
        decode(call { http.post("$baseUrl/v1/agents/${id.encodeURLPathPart()}/duplicate") {
            json(buildJsonObject {
                name?.let { put("name", JsonPrimitive(it)) }
                owner?.let { put("owner", JsonPrimitive(it)) }
            })
        } }, ChatAgent.serializer())

    // ── Proposals inbox (SPEC §264, §423) ───────────────────────────────────

    /** What waits for this person, by agent. [BrainApiException] 404 `agents.proposals_inbox_off` when the server has it off. */
    suspend fun proposalSummary(): ProposalSummary =
        decode(call { http.get("$baseUrl/v1/agents/proposals/summary") { auth() } }, ProposalSummary.serializer())

    /** Proposals of all the agents ([status]: pending|approved|rejected|executed|failed|all). */
    suspend fun proposals(status: String = "pending"): List<AgentProposal> =
        decode(call { http.get("$baseUrl/v1/agents/proposals") { auth(); parameter("status", status) } },
            AgentProposalList.serializer()).results

    /** Approves: the server runs the frozen call as the person. 403 unless the token is the owner's app/web login; 409 when already decided. */
    suspend fun approveProposal(id: String): AgentProposal =
        decode(call { http.post("$baseUrl/v1/agents/proposals/${id.encodeURLPathPart()}/approve") { auth() } }, AgentProposal.serializer())

    suspend fun rejectProposal(id: String): AgentProposal =
        decode(call { http.post("$baseUrl/v1/agents/proposals/${id.encodeURLPathPart()}/reject") { auth() } }, AgentProposal.serializer())

    // ── Roster and home channel (SPEC §425) ─────────────────────────────────

    /** The agents with their live state. [BrainApiException] 404 `agents.roster_off` when the server has the roster off. */
    suspend fun roster(): AgentRoster =
        decode(call { http.get("$baseUrl/v1/agents/roster") { auth() } }, AgentRoster.serializer())

    /** The agent's home conversation (created and pinned when missing). 404 `agents.home_off` when the server has it off. */
    suspend fun openHome(id: String): AgentHome =
        decode(call { http.post("$baseUrl/v1/agents/${id.encodeURLPathPart()}/home") { auth() } }, AgentHome.serializer())

    // ── Agent Studio (SPEC §17.7) ───────────────────────────────────────────

    /** The agents of the Catalogo (SPEC §42): packaged presets and every configured hub's, with `installed_id`. */
    suspend fun hubCatalog(lang: String): io.github.enricof64.eri.shared.history.HubCatalog =
        decode(call { http.get("$baseUrl/v1/hub/catalog") { auth(); parameter("kind", "agent"); parameter("lang", lang) } },
            io.github.enricof64.eri.shared.history.HubCatalog.serializer())

    /** Instruction templates of the builder and the packaged presets shelf, in [lang]. */
    suspend fun templates(lang: String): AgentTemplates =
        decode(call { http.get("$baseUrl/v1/agents/templates") { auth(); parameter("lang", lang) } }, AgentTemplates.serializer())

    /**
     * A private agent from a packaged preset, in [lang] when the preset has it (SPEC §17.8);
     * 409 `agents.preset_installed` when already installed.
     */
    suspend fun installPreset(id: String, owner: String? = null, lang: String? = null): ChatAgent =
        decode(call { http.post("$baseUrl/v1/agents/presets/${id.encodeURLPathPart()}/install") {
            json(buildJsonObject {
                owner?.let { put("owner", JsonPrimitive(it)) }
                lang?.let { put("lang", JsonPrimitive(it)) }
            })
        } }, ChatAgent.serializer())

    /** A new private agent from a preset JSON (the export format), in [lang] when the preset has it. */
    suspend fun importPreset(preset: JsonObject, owner: String? = null, lang: String? = null): ChatAgent =
        decode(call { http.post("$baseUrl/v1/agents/import") {
            json(buildJsonObject {
                put("preset", preset)
                owner?.let { put("owner", JsonPrimitive(it)) }
                lang?.let { put("lang", JsonPrimitive(it)) }
            })
        } }, ChatAgent.serializer())

    /** The agent as a portable preset (the same JSON as the packaged agents), as the server wrote it. */
    suspend fun export(id: String): JsonObject {
        val resp = call { http.get("$baseUrl/v1/agents/${id.encodeURLPathPart()}/export") { auth() } }
        val text = resp.bodyAsText()
        return try {
            BrainJson.parseToJsonElement(text).jsonObject
        } catch (e: Exception) {
            throw BrainApiException(resp.status.value, "decode", "Unexpected response format: ${e.message}", e)
        }
    }

    /** Stored versions, newest first (editors only). */
    suspend fun versions(id: String): List<AgentVersion> =
        decode(call { http.get("$baseUrl/v1/agents/${id.encodeURLPathPart()}/versions") { auth() } }, AgentVersionList.serializer()).versions

    /** Brings back version [n] as a new version (nothing is lost). */
    suspend fun restoreVersion(id: String, n: Int): ChatAgent =
        decode(call { http.post("$baseUrl/v1/agents/${id.encodeURLPathPart()}/versions/$n/restore") { auth() } }, ChatAgent.serializer())

    /** «Aiutami a scriverle»: a draft of the instructions (nothing is saved). */
    suspend fun writeInstructions(req: InstructionsRequest): String =
        decode(call { http.post("$baseUrl/v1/agents/instructions") {
            json(BrainJson.encodeToJsonElement(InstructionsRequest.serializer(), req).jsonObject)
        } }, InstructionsResult.serializer()).instructions

    private fun HttpRequestBuilder.auth() = bearerAuth(token)

    private fun HttpRequestBuilder.json(o: JsonObject) {
        auth()
        contentType(ContentType.Application.Json)
        setBody(o.toString())
    }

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
        /** share-plan body: `tools` null = all tools (omitted), `shared_with` omitted unless the audience is `people`. */
        fun sharePlanBody(tools: List<String>?, sharedWith: List<String>?): JsonObject = buildJsonObject {
            if (tools != null) put("tools", JsonArray(tools.map { JsonPrimitive(it) }))
            if (sharedWith != null) put("shared_with", JsonArray(sharedWith.map { JsonPrimitive(it) }))
        }

        /** The JSON body: every field explicit (`tools: null` = all tools, `model: null` = automatic). */
        fun body(a: AgentWrite, create: Boolean): JsonObject = buildJsonObject {
            put("name", JsonPrimitive(a.name))
            put("description", JsonPrimitive(a.description))
            put("emoji", a.emoji?.let { JsonPrimitive(it) } ?: JsonNull)
            put("color", a.color?.let { JsonPrimitive(it) } ?: JsonNull)
            put("instructions", JsonPrimitive(a.instructions))
            put("model", a.model?.let { JsonPrimitive(it) } ?: JsonNull)
            put("tools", a.tools?.let { l -> JsonArray(l.map { JsonPrimitive(it) }) } ?: JsonNull)
            put("knowledge", JsonArray(a.knowledge.map { k ->
                buildJsonObject {
                    put("type", JsonPrimitive(k.type))
                    k.id?.let { put("id", JsonPrimitive(it)) }
                    k.path?.let { put("path", JsonPrimitive(it)) }
                }
            }))
            put("starters", JsonArray(a.starters.map { JsonPrimitive(it) }))
            put("visibility", JsonPrimitive(a.visibility))
            if (a.visibility == "people") put("shared_with", JsonArray(a.sharedWith.map { JsonPrimitive(it) }))
            if (a.visibility == "people" || a.visibility == "everyone") {
                if (a.shareHousehold.isNotEmpty()) put("share_household", JsonArray(a.shareHousehold.map { JsonPrimitive(it) }))
            }
            if (create) a.owner?.let { put("owner", JsonPrimitive(it)) }
        }
    }
}
