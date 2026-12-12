// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.net

import io.github.enricof64.eri.shared.model.ApiErrorBody
import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.shared.secretcard.SecretCancelRequest
import io.github.enricof64.eri.shared.secretcard.SecretCardApi
import io.github.enricof64.eri.shared.secretcard.SecretCardDto
import io.github.enricof64.eri.shared.secretcard.SecretCardEnvelope
import io.github.enricof64.eri.shared.secretcard.SecretSaveRequest
import io.ktor.client.HttpClient
import io.ktor.client.request.bearerAuth
import io.ktor.client.request.get
import io.ktor.client.request.post
import io.ktor.client.request.setBody
import io.ktor.client.statement.HttpResponse
import io.ktor.client.statement.bodyAsText
import io.ktor.http.ContentType
import io.ktor.http.contentType
import io.ktor.http.encodeURLPathPart
import io.ktor.http.isSuccess
import kotlinx.coroutines.CancellationException

/**
 * The secure setup card's calls (brain-assist SPEC §838): `GET /v1/secret-cards/{id}`, `…/save`, `…/cancel`. The person's own
 * interactive session only (a device token); the server answers 403 to anything else. [SpaceRules] never adds the work-space header.
 *
 * What the person typed goes in ONE request body and nowhere else: not in a URL, not in a log, not in an error. A server refusal is
 * reported as its code and HTTP status; the response body is never copied into the error text (it can only hold names, but a card
 * is exactly where nothing is echoed).
 */
class SecretCardsHttp(
    private val baseUrl: String,
    private val token: String,
    private val http: HttpClient,
) : SecretCardApi {
    override suspend fun get(id: String): SecretCardDto =
        decode(call { http.get("$baseUrl${path(id)}") { bearerAuth(token) } })

    override suspend fun save(id: String, request: SecretSaveRequest): SecretCardDto =
        decode(call {
            http.post("$baseUrl${path(id)}/save") {
                bearerAuth(token)
                contentType(ContentType.Application.Json)
                setBody(BrainJson.encodeToString(SecretSaveRequest.serializer(), request))
            }
        })

    override suspend fun cancel(id: String, nonce: String): SecretCardDto =
        decode(call {
            http.post("$baseUrl${path(id)}/cancel") {
                bearerAuth(token)
                contentType(ContentType.Application.Json)
                setBody(BrainJson.encodeToString(SecretCancelRequest.serializer(), SecretCancelRequest(nonce)))
            }
        })

    private fun path(id: String) = "/v1/secret-cards/${id.encodeURLPathPart()}"

    private suspend fun call(block: suspend () -> HttpResponse): HttpResponse {
        val resp = try {
            block()
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            // the exception text of a failed request can name the URL; it never holds the body, but keep it out anyway
            throw BrainApiException(0, "network", "network error")
        }
        if (!resp.status.isSuccess()) {
            val text = runCatching { resp.bodyAsText() }.getOrDefault("")
            val detail = runCatching { BrainJson.decodeFromString(ApiErrorBody.serializer(), text).error }.getOrNull()
            throw BrainApiException(
                status = resp.status.value,
                code = detail?.code ?: "http_${resp.status.value}",
                message = detail?.code ?: "http_${resp.status.value}",
            )
        }
        return resp
    }

    private suspend fun decode(resp: HttpResponse): SecretCardDto {
        val text = resp.bodyAsText()
        return try {
            BrainJson.decodeFromString(SecretCardEnvelope.serializer(), text).card
        } catch (e: Exception) {
            throw BrainApiException(resp.status.value, "decode", "Unexpected response format")
        }
    }
}
