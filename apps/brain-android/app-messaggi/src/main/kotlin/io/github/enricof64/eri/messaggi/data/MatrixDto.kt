package io.github.enricof64.eri.messaggi.data

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.longOrNull
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.put
import kotlinx.serialization.json.putJsonObject

// Matrix Client-Server API (v1.12) wire types — only the fields ERI Messaggi
// reads or writes. Every model is lenient (`BrainJson`: ignoreUnknownKeys,
// coerceInputValues) so a Synapse/mautrix field we don't model is just dropped.

@Serializable
data class LoginRequest(
    val type: String = "m.login.password",
    val identifier: LoginIdentifier,
    val password: String,
    @SerialName("initial_device_display_name") val initialDeviceDisplayName: String = "ERI Messaggi",
)

@Serializable
data class LoginIdentifier(val type: String = "m.id.user", val user: String)

@Serializable
data class LoginResponse(
    @SerialName("user_id") val userId: String,
    @SerialName("access_token") val accessToken: String,
    @SerialName("device_id") val deviceId: String,
    @SerialName("home_server") val homeServer: String? = null,
)

/** A `GET /sync` reply. `rooms` is null on an empty/initial reply with nothing joined yet.
 * [accountData] is the GLOBAL (not per-room) account data block — only `m.push_rules` is read
 * from it today (see `RoomAccumulator.applySync`'s own doc: the room-level mute override this
 * app sets lands here, never inside a `rooms.join.*.account_data` entry like `m.tag` does), and
 * only present at all when something in it changed since the last `/sync` (ordinary Matrix
 * account-data semantics — the server does not resend it unchanged). */
@Serializable
data class SyncResponse(
    @SerialName("next_batch") val nextBatch: String,
    val rooms: SyncRooms? = null,
    @SerialName("account_data") val accountData: EventChunk? = null,
)

// `rooms.invite` is read by nobody here on purpose: double-puppeting joins a bridge-created DM
// (e.g. right after `start-chat`) directly, and this app never shows the user a raw Matrix invite
// to accept/decline (auto-joining one unconditionally would accept any invite from anybody, not
// just the bridge bot — not worth the risk for a case double-puppeting already covers).
@Serializable
data class SyncRooms(val join: Map<String, JoinedRoom> = emptyMap())

@Serializable
data class JoinedRoom(
    val state: EventChunk? = null,
    val timeline: Timeline? = null,
    @SerialName("unread_notifications") val unreadNotifications: UnreadNotifications? = null,
    /** Per-room account data (e.g. `m.tag` — P3 feedback point 2, "pin a chat"). Reuses
     * [MatrixEvent] even though these events carry no `sender`/`event_id`/`state_key`: every one
     * of those fields is already optional on it. */
    @SerialName("account_data") val accountData: EventChunk? = null,
)

@Serializable
data class EventChunk(val events: List<MatrixEvent> = emptyList())

@Serializable
data class Timeline(
    val events: List<MatrixEvent> = emptyList(),
    val limited: Boolean = false,
    @SerialName("prev_batch") val prevBatch: String? = null,
)

@Serializable
data class UnreadNotifications(@SerialName("notification_count") val notificationCount: Int = 0)

@Serializable
data class MatrixEvent(
    val type: String,
    val sender: String? = null,
    @SerialName("event_id") val eventId: String? = null,
    @SerialName("origin_server_ts") val originServerTs: Long = 0,
    @SerialName("state_key") val stateKey: String? = null,
    val content: JsonObject = JsonObject(emptyMap()),
    /** Top-level `redacts` (room version <= 10); version 11+ moved it into [content]. */
    val redacts: String? = null,
)

/** This event's redaction target under either convention (room version <=10 vs >=11). */
val MatrixEvent.redactedEventId: String? get() = redacts ?: content.str("redacts")

/** `GET /rooms/{id}/messages?dir=b` reply, used to back-fill older history. */
@Serializable
data class MessagesResponse(
    val chunk: List<MatrixEvent> = emptyList(),
    val start: String? = null,
    val end: String? = null,
)

@Serializable
data class SendMessageRequest(val msgtype: String = "m.text", val body: String)

/** `PUT .../send/m.room.message/{txn}` body for an edit (P3 feedback point 4): [body] is the
 * fallback text older clients show ("* new text", by convention); [newContent]/[relatesTo] are
 * what makes a real client fold it into the original message instead — see
 * [io.github.enricof64.eri.messaggi.domain.RoomAccumulator.addOrEditMessage]'s own handling of the
 * receiving side of exactly this shape. */
@Serializable
data class EditMessageRequest(
    val msgtype: String = "m.text",
    val body: String,
    @SerialName("m.new_content") val newContent: EditNewContent,
    @SerialName("m.relates_to") val relatesTo: EditRelatesTo,
)

@Serializable
data class EditNewContent(val msgtype: String = "m.text", val body: String)

@Serializable
data class EditRelatesTo(@SerialName("rel_type") val relType: String = "m.replace", @SerialName("event_id") val eventId: String)

@Serializable
data class SendMessageResponse(@SerialName("event_id") val eventId: String)

/** `POST /_matrix/media/v3/upload` reply. */
@Serializable
data class UploadResponse(@SerialName("content_uri") val contentUri: String)

/** `GET /_matrix/client/v1/media/config` reply (see [MatrixApi.mediaConfig]'s doc). */
@Serializable
data class MediaConfigResponse(@SerialName("m.upload.size") val uploadSize: Long)

@Serializable
data class MatrixError(val errcode: String? = null, val error: String? = null)

/** `GET rooms/{id}/state/m.room.name` content. */
@Serializable
data class RoomNameContent(val name: String? = null)

/** `GET rooms/{id}/joined_members` reply. */
@Serializable
data class JoinedMembersResponse(val joined: Map<String, JoinedMember> = emptyMap())

@Serializable
data class JoinedMember(@SerialName("display_name") val displayName: String? = null)

/** `POST pushers/set` body to register (or renew) a Matrix push gateway pusher. */
@Serializable
data class PusherSetRequest(
    val pushkey: String,
    val kind: String = "http",
    @SerialName("app_id") val appId: String,
    @SerialName("app_display_name") val appDisplayName: String,
    @SerialName("device_display_name") val deviceDisplayName: String,
    val lang: String = "en",
    val data: PusherSetData,
    val append: Boolean = false,
)

/** `format = "event_id_only"` (SPEC: privacy — see `push/PushGatewayPayload.kt`'s doc) is what
 * keeps message text and sender out of the payload Synapse hands the gateway. */
@Serializable
data class PusherSetData(val url: String, val format: String? = null)

// --- small JsonObject accessors (the content maps are untyped on purpose: a
// bridge adds fields no client should need to know the full shape of). ---

fun JsonObject.str(key: String): String? = this[key]?.jsonPrimitive?.contentOrNull
fun JsonObject.long(key: String): Long? = this[key]?.jsonPrimitive?.longOrNull
fun JsonObject.int(key: String): Int? = this[key]?.jsonPrimitive?.intOrNull
fun JsonObject.bool(key: String): Boolean? = this[key]?.jsonPrimitive?.booleanOrNull
fun JsonObject.obj(key: String): JsonObject? = this[key] as? JsonObject
fun JsonElement.asObjectOrNull(): JsonObject? = this as? JsonObject

// --- media/location accessors, shared by RoomAccumulator for both the fresh-message and the
// `m.replace` edit path (see addOrEditMessage) ---

/** `content.info`, e.g. `{"mimetype": "image/jpeg", "w": 932, "h": 582, "size": 102146}`. */
fun JsonObject.info(): JsonObject? = obj("info")

/** `content.url`: the `mxc://` location of the main file, for `m.image`/`m.video`/`m.audio`/
 * `m.file`. Never the thumbnail — this bridge pair does not send one (see [ChatMessage]'s doc). */
fun JsonObject.mediaUrl(): String? = str("url")

/** `content.geo_uri` for an `m.location` message. */
fun JsonObject.geoUri(): String? = str("geo_uri")

/** `content["org.matrix.msc3245.voice"]` present (even as an empty object) marks a voice note
 * rather than a plain audio file attachment — exactly the MSC both mautrix-whatsapp and
 * mautrix-gmessages read on the way out (verified live in each bridge's own advertised
 * `com.beeper.room_features`, 2026-11-09). */
fun JsonObject.isVoiceMessage(): Boolean = containsKey("org.matrix.msc3245.voice")

/** Builds an `m.room.message` content for an already-uploaded `mxc://` file (P1 points 1-5: image,
 * video, audio/voice; [isVoice] adds `org.matrix.msc3245.voice` — see
 * [io.github.enricof64.eri.messaggi.data.MatrixSyncEngine.sendAudio]'s doc on what that marker
 * decides bridge-side). [body]/[filename] are the same string on purpose: neither bridge shows a
 * caption UI distinct from the filename for a plain (uncaptioned) send, and this is simpler than
 * tracking which of the two a future caption feature should change. */
fun mediaMessageContent(
    msgtype: String,
    mxcUrl: String,
    filename: String,
    mimeType: String,
    sizeBytes: Long,
    widthPx: Int? = null,
    heightPx: Int? = null,
    durationMillis: Long? = null,
    isVoice: Boolean = false,
): JsonObject = buildJsonObject {
    put("msgtype", msgtype)
    put("body", filename)
    put("filename", filename)
    put("url", mxcUrl)
    putJsonObject("info") {
        put("mimetype", mimeType)
        put("size", sizeBytes)
        widthPx?.let { put("w", it) }
        heightPx?.let { put("h", it) }
        durationMillis?.let { put("duration", it) }
    }
    if (isVoice) {
        putJsonObject("org.matrix.msc3245.voice") {}
        durationMillis?.let { putJsonObject("org.matrix.msc1767.audio") { put("duration", it) } }
    }
}

/** Builds an `m.location` content (P1 point 6). [body]/[formattedBody] mirror exactly the shape
 * a real incoming WhatsApp location carries on this homeserver (verified live, 2026-11-09, shape
 * sanitized here with placeholder coordinates — never the real ones a contact actually sent:
 * `"Location: 45.12345° N 7.65432° E\n\nhttps://maps.google.com/?q=45.12345,7.65432"` plus an
 * HTML link) — matching it means an older/other Matrix client that ignores `geo_uri` still shows a
 * usable Google Maps link instead of a bare coordinate string, and gives any bridge that falls
 * back to plain text on the way out (see [io.github.enricof64.eri.messaggi.data.MatrixSyncEngine.
 * sendLocation]'s doc: SMS/RCS does not support `m.location` at all) something real to deliver
 * instead of a geo URI the other side cannot click. [latitude]/[longitude] must already be
 * formatted with [java.util.Locale.ROOT] by the caller — a locale that uses `,` for the decimal
 * separator would otherwise corrupt `geo_uri` silently. */
fun locationMessageContent(latitude: String, longitude: String): JsonObject {
    val mapsUrl = "https://maps.google.com/?q=$latitude,$longitude"
    val body = "Location: $latitude, $longitude\n\n$mapsUrl"
    return buildJsonObject {
        put("msgtype", "m.location")
        put("body", body)
        put("format", "org.matrix.custom.html")
        put("formatted_body", "Location: <a href=\"$mapsUrl\">$latitude, $longitude</a><br>")
        put("geo_uri", "geo:$latitude,$longitude")
    }
}

/** `mxc://server/mediaId` -> `(server, mediaId)`, or `null` for anything not shaped like that —
 * shared by every loader that fetches real media bytes ([AvatarLoader], [MediaFileCache],
 * [ImageThumbnailLoader]) so the one parsing rule lives in one place. */
fun parseMxcUrl(url: String): Pair<String, String>? {
    if (!url.startsWith("mxc://")) return null
    val rest = url.removePrefix("mxc://")
    val slash = rest.indexOf('/')
    if (slash <= 0 || slash == rest.length - 1) return null
    return rest.substring(0, slash) to rest.substring(slash + 1)
}

/** `m.relates_to.rel_type`, e.g. `"m.replace"` for an edit. */
fun JsonObject.relType(): String? = obj("m.relates_to")?.str("rel_type")

/** `m.relates_to.event_id`: for an edit, the id of the original event this one replaces. */
fun JsonObject.relatesToEventId(): String? = obj("m.relates_to")?.str("event_id")

/** `m.new_content`: the replacement content of an `m.replace` edit. */
fun JsonObject.newContent(): JsonObject? = obj("m.new_content")
