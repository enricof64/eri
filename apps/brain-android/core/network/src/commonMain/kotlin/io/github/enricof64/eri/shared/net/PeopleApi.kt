// SPDX-License-Identifier: MPL-2.0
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
import io.ktor.http.isSuccess
import kotlinx.coroutines.CancellationException
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject

/**
 * What the person page needs from the server: a path and, for a write, a body; the answer is the JSON as it came. The pages' own
 * models read it (pure, tested there), so a field the server adds never breaks a screen. A refusal is a [BrainApiException].
 */
interface PeopleTransport {
    suspend fun get(path: String): JsonElement
    /** [verb] is POST, PUT, PATCH or DELETE. */
    suspend fun send(verb: String, path: String, body: JsonObject? = null): JsonElement
}

/**
 * [PeopleTransport] over brain-assist's `/v1/app/people/...` (the person page's door; the app never talks to eri-brain-api) and the
 * contacts list `/v1/app/contacts`, for ONE profile. Nothing is cached here.
 */
class PeopleApi(
    serverUrl: String,
    private val token: String,
    private val http: HttpClient,
) : PeopleTransport {
    val baseUrl: String = normalizeServerUrl(serverUrl)

    override suspend fun get(path: String): JsonElement = decode(call { http.get("$baseUrl$path") { auth() } })

    override suspend fun send(verb: String, path: String, body: JsonObject?): JsonElement = decode(call {
        val build: HttpRequestBuilder.() -> Unit = {
            auth()
            if (body != null) {
                contentType(ContentType.Application.Json)
                setBody(body.toString())
            }
        }
        when (verb.uppercase()) {
            "POST" -> http.post("$baseUrl$path", build)
            "PUT" -> http.put("$baseUrl$path", build)
            "PATCH" -> http.patch("$baseUrl$path", build)
            "DELETE" -> http.delete("$baseUrl$path", build)
            else -> throw IllegalArgumentException("verb")
        }
    })

    private fun HttpRequestBuilder.auth() = bearerAuth(token)

    private suspend fun call(block: suspend () -> HttpResponse): HttpResponse {
        val resp = try {
            block()
        } catch (e: CancellationException) {
            throw e
        } catch (e: IllegalArgumentException) {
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

    private suspend fun decode(resp: HttpResponse): JsonElement {
        val text = resp.bodyAsText()
        if (text.isBlank()) return JsonNull
        return try {
            BrainJson.parseToJsonElement(text)
        } catch (e: Exception) {
            throw BrainApiException(resp.status.value, "decode", "unexpected answer: ${e.message}", e)
        }
    }
}

/** A [PeopleTransport] that asks for the real one on each call (the active profile may change, or have no token yet). */
class LazyPeopleTransport(private val open: suspend () -> PeopleTransport) : PeopleTransport {
    override suspend fun get(path: String): JsonElement = open().get(path)
    override suspend fun send(verb: String, path: String, body: JsonObject?): JsonElement = open().send(verb, path, body)
}
