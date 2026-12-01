// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.net

import io.github.enricof64.eri.shared.history.CodeForgeConnection
import io.github.enricof64.eri.shared.history.CodeSession
import io.github.enricof64.eri.shared.model.ApiErrorBody
import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.shared.spaces.AdminSpacesPatch
import io.github.enricof64.eri.shared.spaces.AdminSpacesSetting
import io.github.enricof64.eri.shared.spaces.Space
import io.github.enricof64.eri.shared.spaces.SpaceCandidate
import io.github.enricof64.eri.shared.spaces.SpaceCandidates
import io.github.enricof64.eri.shared.spaces.SpaceCreate
import io.github.enricof64.eri.shared.spaces.SpaceList
import io.github.enricof64.eri.shared.spaces.SpaceMember
import io.github.enricof64.eri.shared.spaces.SpaceMemberBody
import io.github.enricof64.eri.shared.spaces.SpaceMemberList
import io.github.enricof64.eri.shared.spaces.SpaceMemberPatch
import io.github.enricof64.eri.shared.spaces.SpacePatch
import io.github.enricof64.eri.shared.spaces.SpaceProject
import io.github.enricof64.eri.shared.spaces.SpaceProjectCreate
import io.github.enricof64.eri.shared.spaces.SpaceProjectList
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
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonPrimitive

/**
 * Spaces for ONE profile (SPEC §49, §51 through brain-assist's `/v1/app/spaces*`
 * gateway, §56): the person's spaces, their members and projects, the install
 * setting of the administrator, and the forge connections and code sessions of
 * a work space. The gateway acts with this profile's own token; the management
 * routes never carry `X-Brain-Space` ([io.github.enricof64.eri.shared.spaces.SpaceRules.sendsHeader]).
 */
class SpacesApi(
    serverUrl: String,
    private val token: String,
    private val http: HttpClient,
) {
    val baseUrl: String = normalizeServerUrl(serverUrl)

    suspend fun list(): SpaceList = get("/v1/app/spaces", SpaceList.serializer())

    suspend fun create(name: String?): Space =
        send("/v1/app/spaces", Verb.POST, BrainJson.encodeToString(SpaceCreate.serializer(), SpaceCreate(name?.trim()?.ifBlank { null })), Space.serializer())

    suspend fun rename(id: String, name: String): Space =
        send("/v1/app/spaces/${seg(id)}", Verb.PATCH, BrainJson.encodeToString(SpacePatch.serializer(), SpacePatch(name = name.trim())), Space.serializer())

    suspend fun members(id: String): SpaceMemberList = get("/v1/app/spaces/${seg(id)}/members", SpaceMemberList.serializer())

    /** People who can be invited (owner/admin only: 403 otherwise). */
    suspend fun candidates(id: String): List<SpaceCandidate> =
        get("/v1/app/spaces/${seg(id)}/candidates", SpaceCandidates.serializer()).people

    suspend fun addMember(id: String, body: SpaceMemberBody): SpaceMember =
        send("/v1/app/spaces/${seg(id)}/members", Verb.POST, BrainJson.encodeToString(SpaceMemberBody.serializer(), body), SpaceMember.serializer())

    suspend fun updateMember(id: String, userId: String, body: SpaceMemberPatch): SpaceMember =
        send("/v1/app/spaces/${seg(id)}/members/${seg(userId)}", Verb.PATCH,
            BrainJson.encodeToString(SpaceMemberPatch.serializer(), body), SpaceMember.serializer())

    suspend fun removeMember(id: String, userId: String) {
        call { http.delete("$baseUrl/v1/app/spaces/${seg(id)}/members/${seg(userId)}") { auth() } }
    }

    suspend fun projects(id: String): List<SpaceProject> =
        get("/v1/app/spaces/${seg(id)}/projects", SpaceProjectList.serializer()).projects

    suspend fun createProject(id: String, name: String): SpaceProject =
        send("/v1/app/spaces/${seg(id)}/projects", Verb.POST,
            BrainJson.encodeToString(SpaceProjectCreate.serializer(), SpaceProjectCreate(name.trim())), SpaceProject.serializer())

    /** The install-wide `admin_read_all` (server administrators only; 403 otherwise). */
    suspend fun adminSetting(): AdminSpacesSetting = get("/v1/app/admin/settings/spaces", AdminSpacesSetting.serializer())

    suspend fun setAdminReadAll(on: Boolean): AdminSpacesSetting =
        send("/v1/app/admin/settings/spaces", Verb.PATCH,
            BrainJson.encodeToString(AdminSpacesPatch.serializer(), AdminSpacesPatch(on)), AdminSpacesSetting.serializer())

    // ── forge connections of a work space (SPEC §54.7) ─────────────────────────
    /**
     * The connections linked to [spaceId] (read from the personal profile, no
     * space header). Linking a saved connection is a dashboard action
     * (`code.web_only`): the app only shows them.
     */
    suspend fun spaceConnections(spaceId: String): List<CodeForgeConnection> =
        decode(call { http.get("$baseUrl/v1/code/connections") { auth(); parameter("space_id", spaceId) } },
            CodeConnectionList.serializer()).connections

    /** `PATCH /v1/code/sessions/{id} {visibility}` (SPEC §55.3): its author or an owner/admin. */
    suspend fun setSessionVisibility(sessionId: String, visibility: String): CodeSession {
        val body = buildJsonObject { put("visibility", JsonPrimitive(visibility)) }.toString()
        return send("/v1/code/sessions/${seg(sessionId)}", Verb.PATCH, body, CodeSession.serializer())
    }

    // ── the person's own preferences (personal context, no space header) ──────
    /** `default_scope` of `GET /v1/skills` (SPEC §53.5): `personal` | `work` | `everywhere`; null = older server. */
    suspend fun skillsDefaultScope(): String? =
        get("/v1/skills", JsonObject.serializer())["default_scope"]?.jsonPrimitive?.contentOrNull

    suspend fun setSkillsDefaultScope(scope: String) {
        val body = buildJsonObject { put("default_scope", JsonPrimitive(scope)) }.toString()
        send("/v1/skills/settings", Verb.PUT, body, JsonObject.serializer())
    }

    private enum class Verb { POST, PATCH, PUT }

    private fun seg(s: String) = s.encodeURLPathPart()

    private fun HttpRequestBuilder.auth() = bearerAuth(token)

    private suspend fun <T> get(path: String, ser: KSerializer<T>): T =
        decode(call { http.get("$baseUrl$path") { auth() } }, ser)

    private suspend fun <T> send(path: String, verb: Verb, json: String, ser: KSerializer<T>): T {
        val block: HttpRequestBuilder.() -> Unit = {
            auth()
            contentType(ContentType.Application.Json)
            setBody(json)
        }
        return decode(call {
            when (verb) {
                Verb.POST -> http.post("$baseUrl$path", block)
                Verb.PATCH -> http.patch("$baseUrl$path", block)
                Verb.PUT -> http.put("$baseUrl$path", block)
            }
        }, ser)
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
                // brain-assist's shape first, then the gateway's `X-Error-Code` (mem0-api's code)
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

@Serializable
data class CodeConnectionList(val connections: List<CodeForgeConnection> = emptyList())
