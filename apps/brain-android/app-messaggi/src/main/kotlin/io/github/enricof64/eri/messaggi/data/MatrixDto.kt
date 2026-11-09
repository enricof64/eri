package io.github.enricof64.eri.messaggi.data

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.contentOrNull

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

/** A `GET /sync` reply. `rooms` is null on an empty/initial reply with nothing joined yet. */
@Serializable
data class SyncResponse(
    @SerialName("next_batch") val nextBatch: String,
    val rooms: SyncRooms? = null,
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

@Serializable
data class MatrixError(val errcode: String? = null, val error: String? = null)

// --- small JsonObject accessors (the content maps are untyped on purpose: a
// bridge adds fields no client should need to know the full shape of). ---

fun JsonObject.str(key: String): String? = this[key]?.jsonPrimitive?.contentOrNull
fun JsonObject.obj(key: String): JsonObject? = this[key] as? JsonObject
fun JsonElement.asObjectOrNull(): JsonObject? = this as? JsonObject

/** `m.relates_to.rel_type`, e.g. `"m.replace"` for an edit. */
fun JsonObject.relType(): String? = obj("m.relates_to")?.str("rel_type")

/** `m.relates_to.event_id`: for an edit, the id of the original event this one replaces. */
fun JsonObject.relatesToEventId(): String? = obj("m.relates_to")?.str("event_id")

/** `m.new_content`: the replacement content of an `m.replace` edit. */
fun JsonObject.newContent(): JsonObject? = obj("m.new_content")
