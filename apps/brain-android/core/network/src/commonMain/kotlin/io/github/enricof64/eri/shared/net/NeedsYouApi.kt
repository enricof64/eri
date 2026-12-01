// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.net

import io.github.enricof64.eri.shared.model.ApiErrorBody
import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.shared.needsyou.NeedsYou
import io.github.enricof64.eri.shared.needsyou.NeedsYouLang
import io.ktor.client.HttpClient
import io.ktor.client.request.HttpRequestBuilder
import io.ktor.client.request.bearerAuth
import io.ktor.client.request.get
import io.ktor.client.request.parameter
import io.ktor.client.statement.HttpResponse
import io.ktor.client.statement.bodyAsText
import io.ktor.http.isSuccess
import kotlinx.coroutines.CancellationException

/**
 * Client of «Needs you» («Serve a te», brain-assist SPEC §421) for ONE profile: the person's own card. Shared by ERI
 * Brain and ERI Chat (the same JSON, the same card).
 */
class NeedsYouApi(
    serverUrl: String,
    private val token: String,
    private val http: HttpClient,
) {
    val baseUrl: String = normalizeServerUrl(serverUrl)

    /**
     * The card. `null` when the server does not offer it: 404 (`needs_you.disabled`, or a server that predates it) or
     * 403 (a token that cannot have it). [lang] is the phone's language (`it`, `it-IT`…): only `en`, `it` and `fr` are sent
     * (the server answers 422 to any other), so the titles come in the person's language when the server has it. Any other failure throws [BrainApiException]: «could not load» is not «nothing waiting».
     */
    suspend fun get(lang: String? = null): NeedsYou? {
        val resp = call { http.get("$baseUrl/v1/app/needs-you") { auth(); NeedsYouLang.param(lang)?.let { parameter("lang", it) } } }
            ?: return null
        val text = resp.bodyAsText()
        return try {
            BrainJson.decodeFromString(NeedsYou.serializer(), text)
        } catch (e: Exception) {
            throw BrainApiException(resp.status.value, "decode", "Unexpected response format: ${e.message}", e)
        }
    }

    private fun HttpRequestBuilder.auth() = bearerAuth(token)

    private suspend fun call(block: suspend () -> HttpResponse): HttpResponse? {
        val resp = try {
            block()
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            throw BrainApiException(0, "network", e.message ?: e::class.simpleName ?: "network error", e)
        }
        if (resp.status.value == 404 || resp.status.value == 403) return null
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
}
