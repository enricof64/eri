// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.net

import io.github.enricof64.eri.shared.model.ApiErrorBody
import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.shared.skills.CatalogSkill
import io.github.enricof64.eri.shared.skills.SkillEntry
import io.github.enricof64.eri.shared.skills.SkillsCatalog
import io.github.enricof64.eri.shared.skills.SkillsList
import io.ktor.client.HttpClient
import io.ktor.client.request.HttpRequestBuilder
import io.ktor.client.request.bearerAuth
import io.ktor.client.request.get
import io.ktor.client.request.parameter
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
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject

/**
 * Client of ERI Skills (`/v1/skills`, SPEC brain-assist §42) for ONE profile:
 * the token's own skills and the person's on/off and mode for each.
 */
class SkillsApi(
    serverUrl: String,
    private val token: String,
    private val http: HttpClient,
) {
    val baseUrl: String = normalizeServerUrl(serverUrl)

    suspend fun list(): SkillsList = decode(call { http.get("$baseUrl/v1/skills") { auth() } }, SkillsList.serializer())

    /**
     * The person's own choice; only the non-null arguments are sent. `reset` = back to the default.
     * [where] (`chat` | `code`, §42.11) with [enabled]: on/off for that side only, the other kept.
     * [target]: who uses it (`chat` | `code` | `both`).
     */
    suspend fun setState(
        id: String, enabled: Boolean? = null, mode: String? = null, reset: Boolean = false,
        where: String? = null, target: String? = null,
    ): SkillEntry {
        val body = buildJsonObject {
            enabled?.let { put("enabled", JsonPrimitive(it)) }
            mode?.let { put("mode", JsonPrimitive(it)) }
            where?.let { put("where", JsonPrimitive(it)) }
            target?.let { put("target", JsonPrimitive(it)) }
            if (reset) put("reset", JsonPrimitive(true))
        }
        return decode(call {
            http.put("$baseUrl/v1/skills/${id.encodeURLPathPart()}/state") {
                auth()
                contentType(ContentType.Application.Json)
                setBody(body.toString())
            }
        }, SkillEntry.serializer())
    }

    /** §42.11: installed skills + the hub's not installed yet, only those for [target] (`chat` | `code`). */
    suspend fun catalog(target: String? = null, lang: String? = null): SkillsCatalog = decode(call {
        http.get("$baseUrl/v1/skills/catalog") {
            auth()
            target?.let { parameter("target", it) }
            lang?.let { parameter("lang", it) }
        }
    }, SkillsCatalog.serializer())

    /** One tap: install the hub skill [hubId] for me and turn it on for [where] (`chat` | `code`). */
    suspend fun install(hubId: String, where: String? = null, lang: String? = null): CatalogSkill {
        val body = buildJsonObject {
            put("hub_id", JsonPrimitive(hubId))
            where?.let { put("where", JsonPrimitive(it)) }
            lang?.let { put("lang", JsonPrimitive(it)) }
        }
        return decode(call {
            http.post("$baseUrl/v1/skills/catalog/install") {
                auth()
                contentType(ContentType.Application.Json)
                setBody(body.toString())
            }
        }, CatalogSkill.serializer())
    }

    /** One choice for every skill of a collection (§42.8: `POST /v1/skills/bulk`). */
    suspend fun setCollection(collection: String, enabled: Boolean) {
        val body = buildJsonObject {
            put("collection", JsonPrimitive(collection))
            put("enabled", JsonPrimitive(enabled))
        }
        call {
            http.post("$baseUrl/v1/skills/bulk") {
                auth()
                contentType(ContentType.Application.Json)
                setBody(body.toString())
            }
        }
    }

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
}
