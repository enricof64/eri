// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared.net

import io.github.enricof64.eri.shared.filing.FilingCardAnswer
import io.github.enricof64.eri.shared.filing.FilingCards
import io.github.enricof64.eri.shared.filing.FilingItemRef
import io.github.enricof64.eri.shared.filing.FilingPolicyView
import io.github.enricof64.eri.shared.filing.FilingSessionView
import io.github.enricof64.eri.shared.filing.FilingStep
import io.github.enricof64.eri.shared.filing.FilingStepAnswer
import io.github.enricof64.eri.shared.model.ApiErrorBody
import io.github.enricof64.eri.shared.model.BrainJson
import io.ktor.client.HttpClient
import io.ktor.client.request.HttpRequestBuilder
import io.ktor.client.request.bearerAuth
import io.ktor.client.request.get
import io.ktor.client.request.post
import io.ktor.client.request.setBody
import io.ktor.client.statement.HttpResponse
import io.ktor.client.statement.bodyAsText
import io.ktor.http.ContentType
import io.ktor.http.contentType
import io.ktor.http.isSuccess
import kotlinx.coroutines.CancellationException
import kotlinx.serialization.KSerializer
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.add
import kotlinx.serialization.json.put

/**
 * The filing assistant's cards and weekly session (brain-assist SPEC §999.5) of ONE profile. A refusal arrives as [BrainApiException] with the
 * server's stable code (`filing.off` 409 while the filer is off, `filing.bad_nonce` 403, `filing.sensitive_shared` 409, `filing.folder_gone` 409…).
 * Nothing here is cached: a card is answered with its own nonce.
 */
class FilingApi(
    serverUrl: String,
    private val token: String,
    private val http: HttpClient,
) {
    val baseUrl: String = normalizeServerUrl(serverUrl)

    suspend fun cards(): FilingCards = decode(call { http.get("$baseUrl/v1/filing/cards") { auth() } }, FilingCards.serializer())

    /** `approve` (the proposed folder), `other` ([space]+[folder]), `keep` (never move it) or `later`. [anyway] only when the person said so. */
    suspend fun answerCard(id: String, action: String, nonce: String, space: String? = null, folder: String? = null, anyway: Boolean = false): FilingCardAnswer {
        val body = buildJsonObject {
            put("nonce", nonce)
            if (action == "other" && space != null && folder != null) { put("space", space); put("folder", folder) }
            if (anyway) put("anyway", true)
        }
        return decode(call { http.post("$baseUrl/v1/filing/cards/$id/$action") { json(body) } }, FilingCardAnswer.serializer())
    }

    suspend fun session(): FilingSessionView = decode(call { http.get("$baseUrl/v1/filing/session") { auth() } }, FilingSessionView.serializer())

    suspend fun startSession(): FilingStep {
        val r = decodeObject(call { http.post("$baseUrl/v1/filing/session/start") { json(JsonObject(emptyMap())) } })
        return BrainJson.decodeFromJsonElement(FilingStep.serializer(), r["session"] ?: JsonObject(emptyMap()))
    }

    suspend fun answerStep(session: String, step: String, action: String, items: List<FilingItemRef> = emptyList(), anyway: Boolean = false): FilingStepAnswer {
        val body = buildJsonObject {
            put("step", step)
            put("action", action)
            if (action == "yes") put("items", buildJsonArray { items.forEach { add(buildJsonObject { put("id", it.id); put("fp", it.fp) }) } })
            if (anyway) put("anyway", true)
        }
        return decode(call { http.post("$baseUrl/v1/filing/session/$session/answer") { json(body) } }, FilingStepAnswer.serializer())
    }

    /** The policy of one space (the folders «another place» may pick). */
    suspend fun policy(space: String): FilingPolicyView = decode(call { http.get("$baseUrl/v1/filing/policy/$space") { auth() } }, FilingPolicyView.serializer())

    private fun HttpRequestBuilder.auth() = bearerAuth(token)

    private fun HttpRequestBuilder.json(body: JsonObject) {
        auth()
        contentType(ContentType.Application.Json)
        setBody(body.toString())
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
            throw BrainApiException(resp.status.value, "bad_response", "Unreadable answer: ${e.message}", e)
        }
    }

    private suspend fun decodeObject(resp: HttpResponse): JsonObject = try {
        BrainJson.parseToJsonElement(resp.bodyAsText()) as? JsonObject ?: JsonObject(emptyMap())
    } catch (e: Exception) {
        throw BrainApiException(resp.status.value, "bad_response", "Unreadable answer: ${e.message}", e)
    }
}
