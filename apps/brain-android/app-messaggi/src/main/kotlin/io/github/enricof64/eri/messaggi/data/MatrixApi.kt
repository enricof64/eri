package io.github.enricof64.eri.messaggi.data

import io.github.enricof64.eri.shared.net.normalizeServerUrl
import io.ktor.client.HttpClient
import io.ktor.client.call.body
import io.ktor.client.request.get
import io.ktor.client.request.header
import io.ktor.client.request.post
import io.ktor.client.request.put
import io.ktor.client.request.setBody
import io.ktor.client.statement.HttpResponse
import io.ktor.http.ContentType
import io.ktor.http.contentType
import io.ktor.http.isSuccess
import java.net.URLEncoder
import java.util.UUID

/** Any non-2xx reply from the homeserver, with Synapse's own `errcode`/`error` when it sent one. */
class MatrixApiException(val status: Int, val errcode: String?, message: String?) : Exception(message ?: "HTTP $status")

/** Thin wrapper over the plain Matrix Client-Server REST API (v1.12) — see the module README for
 * why this talks to it directly instead of the matrix-rust-sdk Kotlin bindings. */
class MatrixApi(private val client: HttpClient) {

    suspend fun login(homeserverUrl: String, username: String, password: String): LoginResponse {
        val base = normalizeServerUrl(homeserverUrl)
        val response = client.post("$base/_matrix/client/v3/login") {
            contentType(ContentType.Application.Json)
            setBody(LoginRequest(identifier = LoginIdentifier(user = username), password = password))
        }
        return response.bodyOrThrow()
    }

    suspend fun logout(homeserverUrl: String, token: String) {
        val base = normalizeServerUrl(homeserverUrl)
        client.post("$base/_matrix/client/v3/logout") { header("Authorization", "Bearer $token") }
    }

    /** `timeoutMs` is the server's long-poll budget; a fresh account has no [since] (full sync). */
    suspend fun sync(homeserverUrl: String, token: String, since: String?, timeoutMs: Long): SyncResponse {
        val base = normalizeServerUrl(homeserverUrl)
        val query = buildString {
            append("timeout=").append(timeoutMs)
            if (since != null) append("&since=").append(encode(since))
        }
        val response = client.get("$base/_matrix/client/v3/sync?$query") { header("Authorization", "Bearer $token") }
        return response.bodyOrThrow()
    }

    suspend fun sendText(homeserverUrl: String, token: String, roomId: String, body: String): SendMessageResponse {
        val base = normalizeServerUrl(homeserverUrl)
        val txnId = UUID.randomUUID().toString()
        val response = client.put(
            "$base/_matrix/client/v3/rooms/${encode(roomId)}/send/m.room.message/${encode(txnId)}",
        ) {
            header("Authorization", "Bearer $token")
            contentType(ContentType.Application.Json)
            setBody(SendMessageRequest(body = body))
        }
        return response.bodyOrThrow()
    }

    /** Backward history page (`dir=b`), [from] is a `prev_batch`/`end` token from a previous call or sync. */
    suspend fun olderMessages(homeserverUrl: String, token: String, roomId: String, from: String, limit: Int = 30): MessagesResponse {
        val base = normalizeServerUrl(homeserverUrl)
        val response = client.get(
            "$base/_matrix/client/v3/rooms/${encode(roomId)}/messages?from=${encode(from)}&dir=b&limit=$limit",
        ) { header("Authorization", "Bearer $token") }
        return response.bodyOrThrow()
    }

    private suspend inline fun <reified T> HttpResponse.bodyOrThrow(): T {
        if (status.isSuccess()) return body()
        val err = runCatching { body<MatrixError>() }.getOrNull()
        throw MatrixApiException(status.value, err?.errcode, err?.error)
    }

    private fun encode(s: String): String = URLEncoder.encode(s, "UTF-8")
}
