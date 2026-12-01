// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.net

import io.github.enricof64.eri.shared.model.ApiErrorBody
import io.github.enricof64.eri.shared.model.BrainJson
import io.ktor.client.HttpClient
import io.ktor.client.request.bearerAuth
import io.ktor.client.request.delete
import io.ktor.client.request.get
import io.ktor.client.request.post
import io.ktor.client.statement.HttpResponse
import io.ktor.client.statement.bodyAsText
import io.ktor.http.isSuccess
import kotlinx.coroutines.CancellationException
import kotlinx.serialization.KSerializer
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

/** One installation of the install's GitHub App the person reaches (SPEC brain-assist §89.2). */
@Serializable
data class GithubInstallation(
    val id: Long = 0,
    val account: String? = null,
    @SerialName("account_type") val accountType: String? = null,
    @SerialName("repository_selection") val repositorySelection: String? = null,
    @SerialName("manage_url") val manageUrl: String? = null,
) {
    val allRepos: Boolean get() = repositorySelection == "all"
}

/** `GET /v1/github`: the person's «Connetti GitHub». */
@Serializable
data class GithubStatus(
    val available: Boolean = false,
    val connected: Boolean = false,
    val login: String? = null,
    val broken: String? = null,
    val installations: List<GithubInstallation> = emptyList(),
    @SerialName("install_url") val installUrl: String? = null,
    val error: String? = null,
)

/** `POST /v1/github/connect`: where the browser goes (GitHub's sign-in). */
@Serializable
data class GithubConnect(val url: String = "", @SerialName("install_url") val installUrl: String? = null)

/**
 * «Connetti GitHub» for ONE profile (`/v1/github`, SPEC brain-assist §89).
 * The sign-in runs in the browser: GitHub sends it back to the dashboard,
 * which finishes it with the person's session (a bearer token cannot,
 * by design); the app only starts it, shows the state and disconnects.
 */
class GithubApi(
    serverUrl: String,
    private val token: String,
    private val http: HttpClient,
) {
    val baseUrl: String = normalizeServerUrl(serverUrl)

    suspend fun status(): GithubStatus =
        decode(call { http.get("$baseUrl/v1/github") { bearerAuth(token) } }, GithubStatus.serializer())

    suspend fun connect(): GithubConnect =
        decode(call { http.post("$baseUrl/v1/github/connect") { bearerAuth(token) } }, GithubConnect.serializer())

    suspend fun sync(): GithubStatus =
        decode(call { http.post("$baseUrl/v1/github/sync") { bearerAuth(token) } }, GithubStatus.serializer())

    suspend fun disconnect() {
        call { http.delete("$baseUrl/v1/github") { bearerAuth(token) } }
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
}
