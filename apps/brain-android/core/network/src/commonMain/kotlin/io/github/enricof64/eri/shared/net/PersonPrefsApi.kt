// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.net

import io.github.enricof64.eri.shared.model.ApiErrorBody
import io.github.enricof64.eri.shared.model.BrainJson
import io.ktor.client.HttpClient
import io.ktor.client.request.HttpRequestBuilder
import io.ktor.client.request.bearerAuth
import io.ktor.client.request.delete
import io.ktor.client.request.get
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
import kotlinx.serialization.json.JsonObject

/**
 * The person's server settings shown in every app (SPEC brain-assist §188), for ONE
 * profile: raw JSON in and out — the models are parsed by `shared.prefs` (pure) and the
 * phone keeps the last answer as its offline copy. Personal routes: never `X-Brain-Space`.
 */
class PersonPrefsApi(
    serverUrl: String,
    private val token: String,
    private val http: HttpClient,
) {
    val baseUrl: String = normalizeServerUrl(serverUrl)

    suspend fun notifyPrefs(): JsonObject = get("/v1/app/notify/prefs")
    suspend fun putNotifyPrefs(patch: JsonObject): JsonObject = send("/v1/app/notify/prefs", Verb.PUT, patch)

    suspend fun proactivePrefs(): JsonObject = get("/v1/proactive/prefs")
    suspend fun putProactivePrefs(patch: JsonObject): JsonObject = send("/v1/proactive/prefs", Verb.PUT, patch)
    /** Today's «Cosa ha fatto ERI». */
    suspend fun proactiveEvents(): JsonObject = get("/v1/proactive/events?limit=100")
    suspend fun acceptProposal(id: String): JsonObject =
        send("/v1/proactive/events/${id.encodeURLPathPart()}/accept", Verb.POST, JsonObject(mapOf("confirm" to kotlinx.serialization.json.JsonPrimitive(true))))
    suspend fun dismissProposal(id: String): JsonObject =
        send("/v1/proactive/events/${id.encodeURLPathPart()}/dismiss", Verb.POST, JsonObject(emptyMap()))

    suspend fun paidModels(): JsonObject = get("/v1/models/paid")
    /** Only `enabled` is accepted from an app (label, price and keys are web-only). */
    suspend fun setPaidModelEnabled(id: String, enabled: Boolean): JsonObject =
        send("/v1/models/paid/models/${id.split('/').joinToString("/") { it.encodeURLPathPart() }}", Verb.PATCH,
            JsonObject(mapOf("enabled" to kotlinx.serialization.json.JsonPrimitive(enabled))))

    suspend fun memoryAccess(): JsonObject = get("/v1/app/memory-access")
    suspend fun linkedApps(): JsonObject = get("/v1/app/linked-apps")
    suspend fun spaces(): JsonObject = get("/v1/app/spaces")

    /** `web_base` of `/v1/integrations` (https only), for the «modifica sul web» links. */
    suspend fun webBase(): String? = runCatching { get("/v1/integrations") }.getOrNull()
        ?.let { (it["web_base"] as? kotlinx.serialization.json.JsonPrimitive)?.takeIf { p -> p.isString }?.content }
        ?.takeIf { it.startsWith("https://") }?.trimEnd('/')

    // ── ERI Note reminders (§188.2) ──
    /** One note's reminders, or all of the person's when [noteId] is null. */
    suspend fun noteReminders(noteId: Long? = null): JsonObject = get("/v1/note-reminders" + (noteId?.let { "?note_id=$it" } ?: ""))
    suspend fun addNoteReminder(noteId: Long, title: String, atEpochSeconds: Long): JsonObject =
        send("/v1/note-reminders", Verb.POST, JsonObject(mapOf(
            "note_id" to kotlinx.serialization.json.JsonPrimitive(noteId),
            "title" to kotlinx.serialization.json.JsonPrimitive(title.take(200)),
            "at" to kotlinx.serialization.json.JsonPrimitive(atEpochSeconds),
        )))
    suspend fun deleteNoteReminder(id: String) {
        call { http.delete("$baseUrl/v1/note-reminders/${id.encodeURLPathPart()}") { auth() } }
    }

    private enum class Verb { PUT, POST, PATCH }

    private fun HttpRequestBuilder.auth() = bearerAuth(token)

    private suspend fun get(path: String): JsonObject = decode(call { http.get("$baseUrl$path") { auth() } })

    private suspend fun send(path: String, verb: Verb, body: JsonObject): JsonObject = decode(call {
        val block: HttpRequestBuilder.() -> Unit = {
            auth()
            contentType(ContentType.Application.Json)
            setBody(body.toString())
        }
        when (verb) {
            Verb.PUT -> http.put("$baseUrl$path", block)
            Verb.POST -> http.post("$baseUrl$path", block)
            Verb.PATCH -> http.patch("$baseUrl$path", block)
        }
    })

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

    private suspend fun decode(resp: HttpResponse): JsonObject {
        if (resp.status.value == 204) return JsonObject(emptyMap())
        val text = resp.bodyAsText()
        return try {
            BrainJson.parseToJsonElement(text) as? JsonObject ?: JsonObject(emptyMap())
        } catch (e: Exception) {
            throw BrainApiException(resp.status.value, "decode", "Unexpected response format: ${e.message}", e)
        }
    }
}
