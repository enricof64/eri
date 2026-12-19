// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.messaggi.data

import io.github.enricof64.eri.shared.net.normalizeServerUrl
import io.ktor.client.HttpClient
import io.ktor.client.call.body
import io.ktor.client.plugins.timeout
import io.ktor.client.request.delete
import io.ktor.client.request.get
import io.ktor.client.request.header
import io.ktor.client.request.post
import io.ktor.client.request.prepareGet
import io.ktor.client.request.put
import io.ktor.client.request.setBody
import io.ktor.client.statement.HttpResponse
import io.ktor.client.statement.bodyAsChannel
import io.ktor.http.ContentType
import io.ktor.http.HttpStatusCode
import io.ktor.http.contentType
import io.ktor.http.isSuccess
import io.ktor.utils.io.readAvailable
import kotlin.uuid.ExperimentalUuidApi
import kotlin.uuid.Uuid
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.add
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put

/** Where [MatrixApi.downloadMediaStreaming] puts the bytes: [write] the first [length] bytes of [buffer]. */
interface DownloadSink {
    fun write(buffer: ByteArray, length: Int)

    fun close()
}

/** Media moves tens of MiB over a mobile uplink: the shared 90 s client limit is far too short (as in CodeApi). The
 * socket limit stays finite so a stalled transfer still fails. */
internal const val MEDIA_TRANSFER_TIMEOUT_MS = 30 * 60_000L
internal const val MEDIA_SOCKET_TIMEOUT_MS = 120_000L

@OptIn(ExperimentalUuidApi::class)
private fun newTxnId(): String = Uuid.random().toString()

/** Any non-2xx reply from the homeserver, with Synapse's own `errcode`/`error` when it sent one. */
class MatrixApiException(val status: Int, val errcode: String?, message: String?) : Exception(message ?: "HTTP $status") {
    /** The homeserver itself said the token is dead. A bare 401 (a proxy or auth gateway in front of Synapse) does not
     * say that: it must not delete the session. */
    val isUnknownToken: Boolean get() = errcode == "M_UNKNOWN_TOKEN"
}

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

    /** `timeoutMs` is the server's long-poll budget; a fresh account has no [since] (full sync).
     *
     * [SYNC_FILTER] is sent inline (`filter=<url-encoded JSON>`), never `POST /user/{id}/filter`
     * (that creates a *persistent* filter object on the owner's own account for no benefit here).
     * Measured live against the real homeserver, 2026-11-10, 402 joined rooms: `lazy_load_members`
     * ALONE (default ~10-event timeline, unchanged) shrank a cold/initial sync from 8,025,756 to
     * 7,338,671 bytes (-8.6%), member events in it from 5,105 to 4,094 (-20%) — the win this filter
     * is actually for. Raising `timeline.limit` on TOP of that, as a first try at 20 and 30, made
     * the SAME cold sync bigger instead (9,434,914 and 10,813,068 bytes): more senders per room
     * means more lazy-loaded member events to resolve them, and that growth outweighs the lazy
     * saving once the window is bigger than the ~10 Synapse already defaults to. So this filter
     * does NOT also raise `timeline.limit` — the measured win is state-side (fewer resent
     * `m.room.member` events), not timeline-side, and only lazy-loading delivers it. */
    suspend fun sync(homeserverUrl: String, token: String, since: String?, timeoutMs: Long): SyncResponse {
        val base = normalizeServerUrl(homeserverUrl)
        val query = buildString {
            append("timeout=").append(timeoutMs)
            if (since != null) append("&since=").append(encode(since))
            append("&filter=").append(encode(SYNC_FILTER))
        }
        val response = client.get("$base/_matrix/client/v3/sync?$query") { header("Authorization", "Bearer $token") }
        return response.bodyOrThrow()
    }

    suspend fun sendText(homeserverUrl: String, token: String, roomId: String, body: String): SendMessageResponse {
        val base = normalizeServerUrl(homeserverUrl)
        val txnId = newTxnId()
        val response = client.put(
            "$base/_matrix/client/v3/rooms/${encode(roomId)}/send/m.room.message/${encode(txnId)}",
        ) {
            header("Authorization", "Bearer $token")
            contentType(ContentType.Application.Json)
            setBody(SendMessageRequest(body = body))
        }
        return response.bodyOrThrow()
    }

    /** Sends an arbitrary `m.room.message` [content] — the generic path [sendText] above is a
     * special case of (point 1-5 of this phase: images, video, audio/voice, location all go
     * through this one, built by [MatrixSyncEngine] from an already-uploaded `mxc://` url or a
     * `geo_uri`, never from raw bytes — this method itself knows nothing about msgtypes). */
    suspend fun sendContent(homeserverUrl: String, token: String, roomId: String, content: JsonObject, eventType: String = "m.room.message"): SendMessageResponse {
        val base = normalizeServerUrl(homeserverUrl)
        val txnId = newTxnId()
        val response = client.put(
            "$base/_matrix/client/v3/rooms/${encode(roomId)}/send/${encode(eventType)}/${encode(txnId)}",
        ) {
            header("Authorization", "Bearer $token")
            contentType(ContentType.Application.Json)
            setBody(content)
        }
        return response.bodyOrThrow()
    }

    /** `m.upload.size` (bytes) — Synapse's own hard cap, almost always tighter than either
     * bridge's own `max_size` (verified live, 2026-11-09: 50 MiB here against each bridge's
     * 100 MiB-2 GiB) and the real constraint a sender hits first. Callers check a file against
     * this BEFORE spending time reading/uploading it. */
    suspend fun mediaConfig(homeserverUrl: String, token: String): Long {
        val base = normalizeServerUrl(homeserverUrl)
        val response = client.get("$base/_matrix/client/v1/media/config") { header("Authorization", "Bearer $token") }
        val body: MediaConfigResponse = response.bodyOrThrow()
        return body.uploadSize
    }

    /** Uploads raw [bytes] and returns the resulting `mxc://` url. Verified live, 2026-11-09:
     * upload itself was never moved behind the v1-authenticated-media MSC (that only changed
     * download/thumbnail/config) — it has needed a Bearer token on the plain `v3` path since the
     * original Matrix spec, so there is no `v1` upload endpoint to prefer (confirmed: `v1/media/
     * upload` 400s `M_UNRECOGNIZED` on this homeserver). [bytes] is read fully into memory by the
     * caller first (see [MatrixSyncEngine]'s doc on why that is an acceptable trade-off here, not
     * streamed from a `Uri` in this class — a deliberate simplicity choice for a single-user app
     * bounded by [mediaConfig]'s own 50 MiB cap, not an oversight). */
    suspend fun uploadMedia(homeserverUrl: String, token: String, bytes: ByteArray, filename: String, contentType: String): String {
        val base = normalizeServerUrl(homeserverUrl)
        val response = client.post("$base/_matrix/media/v3/upload?filename=${encode(filename)}") {
            header("Authorization", "Bearer $token")
            header("Content-Type", contentType)
            timeout { requestTimeoutMillis = MEDIA_TRANSFER_TIMEOUT_MS; socketTimeoutMillis = MEDIA_SOCKET_TIMEOUT_MS }
            setBody(bytes)
        }
        val body: UploadResponse = response.bodyOrThrow()
        return body.contentUri
    }

    /** Full-resolution raw bytes of an `mxc://` file — unlike [mediaThumbnail], no resizing, for
     * the full-screen image viewer (P1: images only; audio/video go through
     * [downloadMediaToFile] instead, see that method's doc for why). Read fully into memory: the
     * caller ([io.github.enricof64.eri.messaggi.ui.ImageViewerScreen]) downsamples before
     * decoding a real `Bitmap`, so this is bounded by whatever the original photo's file size is,
     * not by its decoded pixel count. */
    suspend fun mediaDownload(homeserverUrl: String, token: String, mxcServer: String, mediaId: String): ByteArray {
        val base = normalizeServerUrl(homeserverUrl)
        val response = client.get(
            "$base/_matrix/client/v1/media/download/${encode(mxcServer)}/${encode(mediaId)}",
        ) {
            header("Authorization", "Bearer $token")
            timeout { requestTimeoutMillis = MEDIA_TRANSFER_TIMEOUT_MS; socketTimeoutMillis = MEDIA_SOCKET_TIMEOUT_MS }
        }
        if (!response.status.isSuccess()) throw MatrixApiException(response.status.value, null, null)
        return response.body()
    }

    /** Streams an `mxc://` file into the sink [openSink] returns (audio/video for `MediaFileCache`, which wraps a
     * file: see `downloadMediaToFile` in `:app-messaggi`): a local
     * file lets `MediaPlayer`/`VideoView` seek correctly, which streaming the
     * authenticated URL directly to them cannot — verified live, 2026-11-09, with a `Range`
     * request against this same homeserver: it replies `200`/full body, not `206`, with no
     * `Accept-Ranges` header at all. Streamed in 8 KiB chunks rather than buffered whole
     * in memory (unlike [mediaDownload]/[uploadMedia]): video can be tens of MiB, and this one
     * path is exercised on every voice-note/video open, not just once per sent message.
     * [openSink] is called only once the server answered 2xx (a failed request leaves nothing behind) and the
     * sink is closed when the body ends or fails. */
    suspend fun downloadMediaStreaming(homeserverUrl: String, token: String, mxcServer: String, mediaId: String, openSink: () -> DownloadSink) {
        val base = normalizeServerUrl(homeserverUrl)
        client.prepareGet(
            "$base/_matrix/client/v1/media/download/${encode(mxcServer)}/${encode(mediaId)}",
        ) {
            header("Authorization", "Bearer $token")
            timeout { requestTimeoutMillis = MEDIA_TRANSFER_TIMEOUT_MS; socketTimeoutMillis = MEDIA_SOCKET_TIMEOUT_MS }
        }.execute { response ->
            if (!response.status.isSuccess()) throw MatrixApiException(response.status.value, null, null)
            val channel = response.bodyAsChannel()
            val buffer = ByteArray(8192)
            val sink = openSink()
            try {
                while (true) {
                    val read = channel.readAvailable(buffer)
                    if (read == -1) break
                    if (read > 0) sink.write(buffer, read)
                }
            } finally {
                sink.close()
            }
        }
    }

    /**
     * The Open Graph preview of [url], asked to OUR homeserver (it fetches the page, not this phone):
     * `GET /_matrix/client/v1/media/preview_url` (authenticated media, spec v1.11), falling back to the older
     * `/_matrix/media/v3/preview_url`. A homeserver with `url_preview_enabled: false` has neither route and
     * answers 404 on both: that is thrown as a 404 [MatrixApiException]. Any other failure (the page cannot be
     * fetched, an address the server's blocklist refuses, rate limit) is thrown with its own status.
     */
    suspend fun previewUrl(homeserverUrl: String, token: String, url: String): JsonObject {
        val base = normalizeServerUrl(homeserverUrl)
        for (path in listOf("/_matrix/client/v1/media/preview_url", "/_matrix/media/v3/preview_url")) {
            val response = client.get("$base$path?url=${encode(url)}") { header("Authorization", "Bearer $token") }
            if (response.status.isSuccess()) return response.body()
            if (response.status.value != 404 && response.status.value != 405) throw MatrixApiException(response.status.value, null, null)
        }
        throw MatrixApiException(404, "M_UNRECOGNIZED", "URL previews are not enabled on this homeserver")
    }

    /** Sends an edit (P3 feedback point 4): `m.new_content` + `m.relates_to: m.replace` on the
     * same room, a fresh transaction id, targeting [eventId]. Caller gates WHO may call this
     * (own-message check, WhatsApp-only, the bridge's 15-minute edit window) — this method itself
     * does not, same division of concerns as [sendText]. */
    suspend fun editText(homeserverUrl: String, token: String, roomId: String, eventId: String, newBody: String): SendMessageResponse {
        val base = normalizeServerUrl(homeserverUrl)
        val txnId = newTxnId()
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

    /** Sends an `m.reaction` (feature request — `m.reaction` support, see
     * [io.github.enricof64.eri.messaggi.domain.MessageReaction]'s own doc): a plain
     * `PUT .../send/m.reaction/{txn}` with an `m.annotation` relation, same shape/transaction
     * convention as [sendText]/[sendContent] — a reaction is its own ordinary (if special-purpose)
     * room event, not a different kind of API call. The caller ([MatrixSyncEngine.toggleReaction])
     * is the one that decides whether to call this or [redactEvent] for a given tap — this method
     * itself does not check whether [key] is already set by this account on [targetEventId]. */
    suspend fun sendReaction(homeserverUrl: String, token: String, roomId: String, targetEventId: String, key: String): SendMessageResponse {
        val base = normalizeServerUrl(homeserverUrl)
        val txnId = newTxnId()
        val response = client.put(
            "$base/_matrix/client/v3/rooms/${encode(roomId)}/send/m.reaction/${encode(txnId)}",
        ) {
            header("Authorization", "Bearer $token")
            contentType(ContentType.Application.Json)
            setBody(reactionContent(targetEventId, key))
        }
        return response.bodyOrThrow()
    }

    /** Redacts [eventId] (feature request: retracting a reaction is a redaction of the ORIGINAL
     * `m.reaction` event, not a new event — see [io.github.enricof64.eri.messaggi.domain.RoomAccumulator]'s
     * own doc on why the accumulator has to remember which exact event id a local reaction was
     * sent as). A plain `PUT .../redact/{eventId}/{txn}`, empty body: the generic Matrix redaction
     * endpoint, usable for any event this account is allowed to redact (today: only its own
     * `m.reaction`s — [MatrixSyncEngine.toggleReaction] is the only caller), not special-cased to
     * reactions in any way here. */
    suspend fun redactEvent(homeserverUrl: String, token: String, roomId: String, eventId: String): SendMessageResponse {
        val base = normalizeServerUrl(homeserverUrl)
        val txnId = newTxnId()
        val response = client.put(
            "$base/_matrix/client/v3/rooms/${encode(roomId)}/redact/${encode(eventId)}/${encode(txnId)}",
        ) {
            header("Authorization", "Bearer $token")
            contentType(ContentType.Application.Json)
            setBody("{}")
        }
        return response.bodyOrThrow()
    }

    /** Sets or clears the `m.favourite` room tag (P3 feedback point 2, "pin a chat") — a plain
     * Matrix room tag (account data), so pinning is visible from any other Matrix client too, not
     * just this app. Thin wrapper over [setTag]; kept as its own named method since every call
     * site already spells "favourite"/"pinned", not a tag name. */
    suspend fun setFavouriteTag(homeserverUrl: String, token: String, userId: String, roomId: String, pinned: Boolean) =
        setTag(homeserverUrl, token, userId, roomId, FAVOURITE_TAG, pinned)

    /** Sets or clears the archive tag ("possiamo metterla in archivio"): a plain Matrix room tag,
     * same reasoning as [setFavouriteTag] — visible from any other Matrix client, not a local-only
     * flag. [ARCHIVE_TAG] is namespaced under `u.` (a client-defined tag), not `m.lowpriority`:
     * that one already has a different, established meaning in other Matrix clients (sort low,
     * still shown) and nothing here can tell whether the owner already uses it for that elsewhere —
     * reusing it for "hide from the list" would silently repurpose whatever it already means to
     * him. */
    suspend fun setArchivedTag(homeserverUrl: String, token: String, userId: String, roomId: String, archived: Boolean) =
        setTag(homeserverUrl, token, userId, roomId, ARCHIVE_TAG, archived)

    /** `PUT`/`DELETE .../user/{id}/rooms/{id}/tags/{tag}` — the one shape [setFavouriteTag] and
     * [setArchivedTag] both are. `DELETE` on a tag that was never set is a no-op per the spec (not
     * an error). */
    private suspend fun setTag(homeserverUrl: String, token: String, userId: String, roomId: String, tag: String, on: Boolean) {
        val base = normalizeServerUrl(homeserverUrl)
        val path = "$base/_matrix/client/v3/user/${encode(userId)}/rooms/${encode(roomId)}/tags/${encode(tag)}"
        val response = if (on) {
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

    /** Sets or clears the stable `m.marked_unread` room account-data event (feature request: "come
     * su whatsapp... rimettere la chat come da leggere") — the spec-defined, purpose-built way to
     * say "show this room's UI as unread" independent of the server's own `notification_count`
     * (see [io.github.enricof64.eri.messaggi.domain.RoomAccumulator]'s own doc on why this is the
     * right mechanism and NOT a local-only fake unread count, which would just get overwritten by
     * the next `/sync`'s real count the same way the bug [sendReadReceipt] fixes did, in reverse).
     * Unlike [setTag]/[setArchivedTag], there is no spec `DELETE` for a plain account-data event —
     * clearing it is a `PUT` with `{"unread": false}`, same request every time, never a different
     * HTTP verb. Body shape per the (originally MSC2867, now stable) spec: `{"unread": <bool>}`. */
    suspend fun setMarkedUnread(homeserverUrl: String, token: String, userId: String, roomId: String, unread: Boolean) {
        val base = normalizeServerUrl(homeserverUrl)
        val path = "$base/_matrix/client/v3/user/${encode(userId)}/rooms/${encode(roomId)}/account_data/${encode(MARKED_UNREAD_TYPE)}"
        val response = client.put(path) {
            header("Authorization", "Bearer $token")
            contentType(ContentType.Application.Json)
            setBody(buildJsonObject { put("unread", unread) })
        }
        response.checkSuccess()
    }

    /** Sends a read receipt (`m.read`) for [eventId] in [roomId] — tells the homeserver the owner has
     * read up to that point, so the room's own `unread_notifications.notification_count` on the
     * NEXT `/sync` reflects that instead of re-reporting the stale pre-read count. This is exactly
     * the piece that was missing before this fix (see [MatrixSyncEngine.markRead]'s own doc for
     * the full mechanism): without it, the server has no record the owner ever read anything, and the
     * very next sync silently overwrites the local "unread = 0" right back with whatever stale
     * count it still has — a chat opened and read comes back marked unread. Empty JSON body per
     * the spec, same request shape as [setFavouriteTag]/[setArchivedTag]'s own `PUT` branch
     * (through [setTag]) — [roomId]/[eventId] are URL-encoded the same way, since both can contain
     * `!`/`$`/`:`. */
    suspend fun sendReadReceipt(homeserverUrl: String, token: String, roomId: String, eventId: String) {
        val base = normalizeServerUrl(homeserverUrl)
        val response = client.post(
            "$base/_matrix/client/v3/rooms/${encode(roomId)}/receipt/m.read/${encode(eventId)}",
        ) {
            header("Authorization", "Bearer $token")
            contentType(ContentType.Application.Json)
            setBody("{}")
        }
        response.checkSuccess()
    }

    /** Mutes/unmutes a room (feature request: "posso silenziare la chat o il gruppo") via a plain
     * Matrix push-rule override — the idiomatic mechanism (also what Element uses): an `override`
     * rule whose own id IS the room id, matching `room_id`, with `actions: []` (deliver nothing).
     * Synced as global account data (`m.push_rules`), so this is visible/effective from any other
     * Matrix client too — same "not a local flag" reasoning as [setFavouriteTag]. Used for BOTH
     * "per sempre" (the rule alone, no expiry) and the timed options (8h/1d/1w — the rule is set
     * the same way here, and the caller is responsible for also remembering a local expiry and
     * calling this again with [muted] = false once it passes; see `MatrixSyncEngine.setMuted`'s
     * own doc on why Matrix push rules have no built-in expiry). `DELETE` on a rule that was never
     * set is a no-op per the spec, same as [setTag]. */
    suspend fun setRoomMuteRule(homeserverUrl: String, token: String, roomId: String, muted: Boolean) {
        val base = normalizeServerUrl(homeserverUrl)
        val path = "$base/_matrix/client/v3/pushrules/global/override/${encode(roomId)}"
        val response = if (muted) {
            client.put(path) {
                header("Authorization", "Bearer $token")
                contentType(ContentType.Application.Json)
                setBody(
                    buildJsonObject {
                        put(
                            "conditions",
                            buildJsonArray {
                                add(
                                    buildJsonObject {
                                        put("kind", "event_match")
                                        put("key", "room_id")
                                        put("pattern", roomId)
                                    },
                                )
                            },
                        )
                        put("actions", buildJsonArray { })
                    },
                )
            }
        } else {
            client.delete(path) { header("Authorization", "Bearer $token") }
        }
        if (!response.status.isSuccess() && response.status != HttpStatusCode.NotFound) {
            val err = runCatching { response.body<MatrixError>() }.getOrNull()
            throw MatrixApiException(response.status.value, err?.errcode, err?.error)
        }
    }

    /** Raw bytes of a thumbnail for an `mxc://` file — Synapse 1.145 serves `/v1/media/thumbnail`
     * only with a Bearer token; the older, unauthenticated `/v3/media/thumbnail` 404s on this
     * homeserver (verified live, 2026-11-09). [method] is `"crop"` (a circular avatar: [width]/
     * [height] equal, see [AvatarLoader]) or `"scale"` (an image bubble thumbnail that should
     * keep its own aspect — see [ImageThumbnailLoader] — never upscaled past the source, which
     * `scale` already guarantees). */
    suspend fun mediaThumbnail(homeserverUrl: String, token: String, mxcServer: String, mediaId: String, width: Int, height: Int, method: String): ByteArray {
        val base = normalizeServerUrl(homeserverUrl)
        val response = client.get(
            "$base/_matrix/client/v1/media/thumbnail/${encode(mxcServer)}/${encode(mediaId)}" +
                "?width=$width&height=$height&method=${encode(method)}",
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

    /** Whether the room is the bridge's WhatsApp `status@broadcast` portal, from its `m.bridge`
     * state (the full state list: the event's state key is bridge-specific so it cannot be GET on its own). */
    suspend fun isWhatsAppStatusRoom(homeserverUrl: String, token: String, roomId: String): Boolean {
        val base = normalizeServerUrl(homeserverUrl)
        val response = client.get("$base/_matrix/client/v3/rooms/${encode(roomId)}/state") { header("Authorization", "Bearer $token") }
        val events = response.bodyOrThrow<List<MatrixEvent>>()
        return events.any {
            (it.type == "m.bridge" || it.type == "uk.half-shot.bridge") &&
                io.github.enricof64.eri.messaggi.domain.WhatsAppStatus.isStatusBridgeEvent(it.stateKey, it.content)
        }
    }

    /** Currently-joined members, each with their display name AND `avatar_url` (the full
     * [JoinedMember], not just the name): the minimal, targeted call behind a push notification's
     * "other member of this DM" fallback, and — since this fix — behind resolving a GROUP
     * message's actual sender (name + photo) too, same call, no new endpoint needed. Deliberately
     * duplicated in miniature from [io.github.enricof64.eri.messaggi.domain.RoomAccumulator],
     * which needs a fully synced room (built from `/sync`) to do the same job — not worth
     * starting the whole sync engine just to label one notification. */
    suspend fun joinedMembers(homeserverUrl: String, token: String, roomId: String): Map<String, JoinedMember> {
        val base = normalizeServerUrl(homeserverUrl)
        val response = client.get(
            "$base/_matrix/client/v3/rooms/${encode(roomId)}/joined_members",
        ) { header("Authorization", "Bearer $token") }
        return response.bodyOrThrow<JoinedMembersResponse>().joined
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

    private fun encode(s: String): String = urlEncode(s)

    private companion object {
        /** `lazy_load_members` on both the room `state` and `timeline` sections — see [sync]'s own
         * doc for the live measurement behind not also touching `timeline.limit`. Member state for
         * a sender this client has never seen stops arriving once it has been seen once; the local
         * cache (`MessaggiLocalStore`) is what keeps that name available across a restart, since a
         * lazy-loaded resync after one no longer resends it (see `RoomAccumulator.restore`'s doc). */
        const val SYNC_FILTER = """{"room":{"state":{"lazy_load_members":true},"timeline":{"lazy_load_members":true}}}"""

        const val FAVOURITE_TAG = "m.favourite"

        /** See [setArchivedTag]'s own doc for why this is a client-namespaced tag, not `m.lowpriority`. */
        const val ARCHIVE_TAG = "u.eri.archived"

        /** The stable spec name (originally MSC2867) — see [setMarkedUnread]'s own doc. */
        const val MARKED_UNREAD_TYPE = "m.marked_unread"
    }
}
