// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared.net

import io.github.enricof64.eri.shared.agentsactivity.AgentsActivity
import io.github.enricof64.eri.shared.model.ApiErrorBody
import io.github.enricof64.eri.shared.model.BrainJson
import io.ktor.client.HttpClient
import io.ktor.client.request.bearerAuth
import io.ktor.client.request.get
import io.ktor.client.statement.HttpResponse
import io.ktor.client.statement.bodyAsText
import io.ktor.http.isSuccess
import kotlinx.coroutines.CancellationException

/** Client of `GET /v1/agents/activity` for ONE profile: the person's own list of who is doing what. */
class AgentsActivityApi(
    serverUrl: String,
    private val token: String,
    private val http: HttpClient,
) {
    val baseUrl: String = normalizeServerUrl(serverUrl)

    /**
     * The list. `null` when the server does not offer it: 404 (`agents.activity_off`, or a server that predates it) or 403.
     * Any other failure throws [BrainApiException]: «could not load» is not «nothing happening».
     */
    suspend fun get(): AgentsActivity? {
        val resp = call { http.get("$baseUrl/v1/agents/activity") { bearerAuth(token) } } ?: return null
        return try {
            BrainJson.decodeFromString(AgentsActivity.serializer(), resp.bodyAsText())
        } catch (e: Exception) {
            throw BrainApiException(resp.status.value, "decode", "Unexpected response format: ${e.message}", e)
        }
    }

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
