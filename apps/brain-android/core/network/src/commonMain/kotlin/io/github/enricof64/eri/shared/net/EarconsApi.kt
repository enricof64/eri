// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.net

import io.github.enricof64.eri.shared.assist.EarconsView
import io.github.enricof64.eri.shared.model.ApiErrorBody
import io.github.enricof64.eri.shared.model.BrainJson
import io.ktor.client.HttpClient
import io.ktor.client.request.bearerAuth
import io.ktor.client.request.get
import io.ktor.client.request.header
import io.ktor.client.request.put
import io.ktor.client.request.setBody
import io.ktor.client.statement.HttpResponse
import io.ktor.client.statement.bodyAsText
import io.ktor.client.statement.readRawBytes
import io.ktor.http.ContentType
import io.ktor.http.HttpHeaders
import io.ktor.http.HttpStatusCode
import io.ktor.http.contentType
import io.ktor.http.encodeURLPathPart
import io.ktor.http.isSuccess
import kotlinx.coroutines.CancellationException

/**
 * Client of the earcon pack (`/v1/app/earcons`, SPEC brain-assist §41) for ONE
 * profile. Conditional GETs: with the ETag of the last answer the server says
 * 304 and nothing is downloaded again.
 */
class EarconsApi(
    serverUrl: String,
    private val token: String,
    private val http: HttpClient,
) {
    val baseUrl: String = normalizeServerUrl(serverUrl)

    /** A conditional answer: [value] is null when the server said 304 (unchanged). */
    data class Fetched<T>(val value: T?, val etag: String?)

    /** The caller's view; `null` value = unchanged since [etag]. */
    suspend fun view(etag: String? = null): Fetched<EarconsView> {
        val resp = call(allowNotModified = true) {
            http.get("$baseUrl/v1/app/earcons") {
                bearerAuth(token)
                etag?.let { header(HttpHeaders.IfNoneMatch, it) }
            }
        }
        val tag = resp.headers[HttpHeaders.ETag]
        if (resp.status == HttpStatusCode.NotModified) return Fetched(null, tag ?: etag)
        return Fetched(decode(resp), tag)
    }

    /** Turns the cues on or off for the token's person (404 `earcons.unavailable` when there is no pack for them). */
    suspend fun setEnabled(enabled: Boolean): EarconsView {
        val resp = call {
            http.put("$baseUrl/v1/app/earcons/prefs") {
                bearerAuth(token)
                contentType(ContentType.Application.Json)
                setBody("""{"enabled":$enabled}""")
            }
        }
        return decode(resp)
    }

    /** One file of the pack; null bytes = unchanged since [etag]. */
    suspend fun file(name: String, etag: String? = null): Fetched<ByteArray> {
        val resp = call(allowNotModified = true) {
            http.get("$baseUrl/v1/app/earcons/files/${name.encodeURLPathPart()}") {
                bearerAuth(token)
                etag?.let { header(HttpHeaders.IfNoneMatch, it) }
            }
        }
        val tag = resp.headers[HttpHeaders.ETag]
        if (resp.status == HttpStatusCode.NotModified) return Fetched(null, tag ?: etag)
        return Fetched(resp.readRawBytes(), tag)
    }

    private suspend fun call(allowNotModified: Boolean = false, block: suspend () -> HttpResponse): HttpResponse {
        val resp = try {
            block()
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            throw BrainApiException(0, "network", e.message ?: e::class.simpleName ?: "network error", e)
        }
        if (allowNotModified && resp.status == HttpStatusCode.NotModified) return resp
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

    private suspend fun decode(resp: HttpResponse): EarconsView {
        val text = resp.bodyAsText()
        return try {
            BrainJson.decodeFromString(EarconsView.serializer(), text)
        } catch (e: Exception) {
            throw BrainApiException(resp.status.value, "decode", "Unexpected response format: ${e.message}", e)
        }
    }
}
