package io.github.enricof64.eri.messaggi.data

import io.github.enricof64.eri.shared.net.normalizeServerUrl
import io.ktor.client.HttpClient
import io.ktor.client.call.body
import io.ktor.client.request.delete
import io.ktor.client.request.get
import io.ktor.client.request.header
import io.ktor.client.request.post
import io.ktor.client.request.put
import io.ktor.client.request.setBody
import io.ktor.client.statement.HttpResponse
import io.ktor.http.ContentType
import io.ktor.http.HttpStatusCode
import io.ktor.http.contentType
import io.ktor.http.isSuccess
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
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

    /** Sends an edit (P3 feedback point 4): `m.new_content` + `m.relates_to: m.replace` on the
     * same room, a fresh transaction id, targeting [eventId]. Caller gates WHO may call this
     * (own-message check, WhatsApp-only, the bridge's 15-minute edit window) — this method itself
     * does not, same division of concerns as [sendText]. */
    suspend fun editText(homeserverUrl: String, token: String, roomId: String, eventId: String, newBody: String): SendMessageResponse {
        val base = normalizeServerUrl(homeserverUrl)
        val txnId = UUID.randomUUID().toString()
        val response = client.put(
            "$base/_matrix/client/v3/rooms/${encode(roomId)}/send/m.room.message/${encode(txnId)}",
        ) {
            header("Authorization", "Bearer $token")
            contentType(ContentType.Application.Json)
            setBody(
                EditMessageRequest(
                    body = "* $newBody",
                    newContent = EditNewContent(body = newBody),
                    relatesTo = EditRelatesTo(eventId = eventId),
                ),
            )
        }
        return response.bodyOrThrow()
    }

    /** Sets or clears the `m.favourite` room tag (P3 feedback point 2, "pin a chat") — a plain
     * Matrix room tag (account data), so pinning is visible from any other Matrix client too, not
     * just this app. `DELETE` on a tag that was never set is a no-op per the spec (not an error). */
    suspend fun setFavouriteTag(homeserverUrl: String, token: String, userId: String, roomId: String, pinned: Boolean) {
        val base = normalizeServerUrl(homeserverUrl)
        val path = "$base/_matrix/client/v3/user/${encode(userId)}/rooms/${encode(roomId)}/tags/m.favourite"
        val response = if (pinned) {
            client.put(path) {
                header("Authorization", "Bearer $token")
                contentType(ContentType.Application.Json)
                setBody("{}")
            }
        } else {
            client.delete(path) { header("Authorization", "Bearer $token") }
        }
        if (!response.status.isSuccess()) {
            val err = runCatching { response.body<MatrixError>() }.getOrNull()
            throw MatrixApiException(response.status.value, err?.errcode, err?.error)
        }
    }

    /** Raw bytes of a cropped thumbnail for an `mxc://` avatar (P2 feedback point 2: contact
     * photos) — Synapse 1.145 serves `/v1/media/thumbnail` only with a Bearer token; the older,
     * unauthenticated `/v3/media/thumbnail` 404s on this homeserver (verified live, 2026-11-09).
     * [sizePx] is both width and height; `method=crop` matches a circular avatar's aspect. */
    suspend fun mediaThumbnail(homeserverUrl: String, token: String, mxcServer: String, mediaId: String, sizePx: Int): ByteArray {
        val base = normalizeServerUrl(homeserverUrl)
        val response = client.get(
            "$base/_matrix/client/v1/media/thumbnail/${encode(mxcServer)}/${encode(mediaId)}" +
                "?width=$sizePx&height=$sizePx&method=crop",
        ) { header("Authorization", "Bearer $token") }
        if (!response.status.isSuccess()) throw MatrixApiException(response.status.value, null, null)
        return response.body()
    }

    /** Registers (or renews) a Matrix push gateway pusher — `POST pushers/set` (push-gateway
     * API). [gatewayUrl] is the gateway's own notify endpoint (e.g. ntfy's
     * `/_matrix/push/v1/notify`); `format: event_id_only` is always used, so Synapse never puts
     * message text or sender in what it hands the gateway (see the push module's doc). */
    suspend fun setPusher(
        homeserverUrl: String,
        token: String,
        pushkey: String,
        gatewayUrl: String,
        appId: String,
        appDisplayName: String,
        deviceDisplayName: String,
    ) {
        val base = normalizeServerUrl(homeserverUrl)
        val response = client.post("$base/_matrix/client/v3/pushers/set") {
            header("Authorization", "Bearer $token")
            contentType(ContentType.Application.Json)
            setBody(
                PusherSetRequest(
                    pushkey = pushkey,
                    appId = appId,
                    appDisplayName = appDisplayName,
                    deviceDisplayName = deviceDisplayName,
                    data = PusherSetData(url = gatewayUrl, format = "event_id_only"),
                ),
            )
        }
        response.checkSuccess()
    }

    /** Deletes a pusher by its (now stale) [pushkey] — the spec's way of removing one is
     * `kind: null` on an otherwise-matching request. A plain data class can't express that with
     * this app's lenient [io.github.enricof64.eri.shared.model.BrainJson] (`explicitNulls =
     * false` drops a null instead of sending it), so the body is built by hand here. */
    suspend fun removePusher(homeserverUrl: String, token: String, pushkey: String, appId: String) {
        val base = normalizeServerUrl(homeserverUrl)
        val body = buildJsonObject {
            put("pushkey", pushkey)
            put("app_id", appId)
            put("kind", JsonNull)
        }
        val response = client.post("$base/_matrix/client/v3/pushers/set") {
            header("Authorization", "Bearer $token")
            contentType(ContentType.Application.Json)
            setBody(body)
        }
        response.checkSuccess()
    }

    /** One event by id — the targeted call a push notification makes instead of a full `/sync`
     * (SPEC: no [io.github.enricof64.eri.messaggi.data.MatrixSyncEngine.start] from a push, see
     * the push module's doc — 494 rooms make a cold sync too slow/expensive just to show one
     * notification). */
    suspend fun getEvent(homeserverUrl: String, token: String, roomId: String, eventId: String): MatrixEvent {
        val base = normalizeServerUrl(homeserverUrl)
        val response = client.get(
            "$base/_matrix/client/v3/rooms/${encode(roomId)}/event/${encode(eventId)}",
        ) { header("Authorization", "Bearer $token") }
        return response.bodyOrThrow()
    }

    /** The room's `m.room.name`, or null if it never set one — a bridge doesn't always (see
     * [io.github.enricof64.eri.messaggi.domain.RoomAccumulator]'s own 1:1 fallback to the other
     * member's name); a 404 here is exactly that case, not an error. */
    suspend fun roomName(homeserverUrl: String, token: String, roomId: String): String? {
        val base = normalizeServerUrl(homeserverUrl)
        val response = client.get(
            "$base/_matrix/client/v3/rooms/${encode(roomId)}/state/m.room.name",
        ) { header("Authorization", "Bearer $token") }
        if (response.status == HttpStatusCode.NotFound) return null
        return response.bodyOrThrow<RoomNameContent>().name?.takeIf { it.isNotBlank() }
    }

    /** Currently-joined members with their display names — the minimal, targeted call behind a
     * push notification's "other member of this DM" fallback. Deliberately duplicated in
     * miniature from [io.github.enricof64.eri.messaggi.domain.RoomAccumulator], which needs a
     * fully synced room (built from `/sync`) to do the same job — not worth starting the whole
     * sync engine just to label one notification. */
    suspend fun joinedMembers(homeserverUrl: String, token: String, roomId: String): Map<String, String?> {
        val base = normalizeServerUrl(homeserverUrl)
        val response = client.get(
            "$base/_matrix/client/v3/rooms/${encode(roomId)}/joined_members",
        ) { header("Authorization", "Bearer $token") }
        return response.bodyOrThrow<JoinedMembersResponse>().joined.mapValues { it.value.displayName }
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

    /** Same check as [bodyOrThrow], for calls whose success body is empty/uninteresting
     * (`pushers/set` replies `{}`). */
    private suspend fun HttpResponse.checkSuccess() {
        if (status.isSuccess()) return
        val err = runCatching { body<MatrixError>() }.getOrNull()
        throw MatrixApiException(status.value, err?.errcode, err?.error)
    }

    private fun encode(s: String): String = URLEncoder.encode(s, "UTF-8")
}
