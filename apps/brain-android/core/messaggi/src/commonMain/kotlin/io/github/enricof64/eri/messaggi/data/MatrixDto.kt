// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.data

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.add
import kotlinx.serialization.json.buildJsonArray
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
    /** `m.receipt` (who read up to which event) and `m.typing`, SPEC §683. */
    val ephemeral: EventChunk? = null,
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

/** Per-member fields from `/joined_members` — the spec already returns [avatarUrl] (an `mxc://`
 * URI) next to [displayName] for each member; nothing new to fetch, this DTO just used to drop
 * the field (see [MatrixApi.joinedMembers]'s own doc on why a push notification's group-chat
 * sender avatar needs it). */
@Serializable
data class JoinedMember(
    @SerialName("display_name") val displayName: String? = null,
    @SerialName("avatar_url") val avatarUrl: String? = null,
)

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

/** SPEC §707: a video the bridge marks as a GIF (WhatsApp «GIF» = a short mp4 played looped, muted, without controls):
 * `info.fi.mau.loop`, or `info.fi.mau.gif` (mautrix' own flag), is true. */
fun JsonObject.isGifVideo(): Boolean = info()?.let { it.bool("fi.mau.loop") == true || it.bool("fi.mau.gif") == true } == true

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
    /** SPEC §707: a GIF sent as a video: the flags mautrix-whatsapp reads (`fi.mau.gif`) and shows on the way in
     * (`fi.mau.loop`, `autoplay`, `hide_controls`, `no_audio`), so the receiver sees a GIF, not a video. */
    isGif: Boolean = false,
    /** SPEC §697: a caption (forwarding a captioned media message): `body` becomes the caption, `filename` stays the name. */
    caption: String? = null,
): JsonObject = buildJsonObject {
    put("msgtype", msgtype)
    put("body", caption?.takeIf { it.isNotBlank() && it != filename } ?: filename)
    put("filename", filename)
    put("url", mxcUrl)
    putJsonObject("info") {
        put("mimetype", mimeType)
        put("size", sizeBytes)
        widthPx?.let { put("w", it) }
        heightPx?.let { put("h", it) }
        durationMillis?.let { put("duration", it) }
        if (isGif) {
            put("fi.mau.gif", true)
            put("fi.mau.loop", true)
            put("fi.mau.autoplay", true)
            put("fi.mau.hide_controls", true)
            put("fi.mau.no_audio", true)
        }
    }
    if (isVoice) {
        putJsonObject("org.matrix.msc3245.voice") {}
        durationMillis?.let { putJsonObject("org.matrix.msc1767.audio") { put("duration", it) } }
    }
}

/** Content of an `m.sticker` EVENT (not a message msgtype): the sticker image already uploaded as [mxcUrl]. */
fun stickerContent(mxcUrl: String, body: String, mimeType: String, sizeBytes: Long, widthPx: Int, heightPx: Int): JsonObject = buildJsonObject {
    put("body", body)
    put("url", mxcUrl)
    putJsonObject("info") {
        put("mimetype", mimeType)
        put("size", sizeBytes)
        put("w", widthPx)
        put("h", heightPx)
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

/** `m.relates_to.m.in_reply_to.event_id`: the event a message replies to (a Matrix reply; carries
 * no `rel_type`). Verified on real mautrix-whatsapp events: incoming bridged replies have exactly
 * this relation and NO `> ` body fallback. */
fun JsonObject.inReplyToEventId(): String? = obj("m.relates_to")?.obj("m.in_reply_to")?.str("event_id")

/** [body] without a legacy reply fallback (`> <@user> quoted` lines + blank line) that OTHER
 * Matrix clients may still prepend; only applied when the event is a reply, so a plain message
 * that merely starts with "> " is never touched. */
fun stripReplyFallback(body: String, isReply: Boolean): String {
    if (!isReply || !body.startsWith("> ")) return body
    val lines = body.split("\n")
    val firstBlank = lines.indexOfFirst { it.isBlank() }
    if (firstBlank < 0 || lines.take(firstBlank).any { !it.startsWith(">") }) return body
    return lines.drop(firstBlank + 1).joinToString("\n").ifBlank { body }
}

/** `m.new_content`: the replacement content of an `m.replace` edit. */
fun JsonObject.newContent(): JsonObject? = obj("m.new_content")

/** `m.relates_to.key`: the emoji on an `m.reaction` (`rel_type: "m.annotation"`) — see
 * [io.github.enricof64.eri.messaggi.domain.RoomAccumulator]'s own `m.reaction` handling. */
fun JsonObject.relatesToKey(): String? = obj("m.relates_to")?.str("key")

/** Builds an `m.reaction` content annotating [targetEventId] with [key] (feature request —
 * `m.reaction` support). Matrix's own shape for a reaction, `rel_type: "m.annotation"` — never
 * `m.replace`/anything else [relType] already reads elsewhere in this file. */
fun reactionContent(targetEventId: String, key: String): JsonObject = buildJsonObject {
    putJsonObject("m.relates_to") {
        put("rel_type", "m.annotation")
        put("event_id", targetEventId)
        put("key", key)
    }
}

// --- "@" mentions (feature request: ERI Messaggi had zero mention support — no "mention"/
// "m.mentions" anywhere in the module before this). Verified against mautrix-whatsapp's own
// bridgev2 source (`pkg/msgconv/from-whatsapp.go` `addMentions`, `pkg/msgconv/from-matrix.go`
// `convertPill`/`parseText`, read live off GitHub for this feature, 2026-11-10) rather than
// guessed from the Matrix spec alone — see this module's own PR description for the full
// reasoning. Two findings that are NOT what a spec-only reading would suggest: ---

/** Every `(userId, inner text)` pair from a `https://matrix.to/#/@user:server` pill anchor in
 * [html] (the companion "intentional mentions" convention alongside the modern `m.mentions` key —
 * [mentionDisplayPairs]'s own doc explains why BOTH matter here). A plain regex scan, not a full
 * HTML parser: every pill this app itself ever sends ([mentionMessageContent]) and every one
 * mautrix-whatsapp itself ever produces on the way in (`fmt.Sprintf("<a href=\"%s\">%s</a>",
 * mxid.URI().MatrixToURL(), html.EscapeString(displayname))`, `from-whatsapp.go` line 121) is
 * exactly this shape. `[\s\S]*?` instead of `.*?` (`RegexOption.DOT_MATCHES_ALL` is JVM-only) since nothing stops a long caption's pill
 * text from containing a literal newline. Deduplicated by id, first-seen wins. */
private val MATRIX_TO_PILL = Regex("""<a\s+href="https://matrix\.to/#/(@[^"]+)">([\s\S]*?)</a>""")

fun extractMatrixToPillPairs(html: String): List<Pair<String, String>> =
    MATRIX_TO_PILL.findAll(html).map { it.groupValues[1] to unescapeMentionHtmlEntities(it.groupValues[2]) }.distinctBy { it.first }.toList()

private fun unescapeMentionHtmlEntities(s: String): String =
    s.replace("&lt;", "<").replace("&gt;", ">").replace("&quot;", "\"").replace("&#39;", "'").replace("&amp;", "&")

/** `(userId, display text)` for every "@" mention [this] (an `m.room.message` `content`, or an
 * `m.new_content` for an edit) carries — the matrix.to pill's own inner text from
 * `formatted_body` when there is one, falling back to the bare MXID as a placeholder for an id
 * listed only in the modern `m.mentions.user_ids` key with no matching pill (rare: a real
 * incoming WhatsApp mention always carries both — `addMentions` above writes the SAME
 * `displayname` into both `Body`/`FormattedBody` in one pass, so this is mostly a defensive
 * fallback, not the common case).
 *
 * DELIBERATELY NOT resolved through this app's own contact-resolution chain here (unlike
 * [io.github.enricof64.eri.messaggi.domain.RoomAccumulator.membersFor]'s composer-autocomplete
 * list, which IS resolved that way): `addMentions` never puts a raw MXID/ghost-id in the VISIBLE
 * text, only in the pill's `href` — the visible pill text is already the bridge's own resolved
 * `displayname` (`cmp.Or(login.RemoteProfile.Name, ghost.Name)`), and it is also the EXACT literal
 * substring `addMentions` already substituted into the plain-text `body` too (same `ReplaceAll`
 * call, same replacement value) — which is what makes it directly usable for highlighting a
 * received mention in place (see
 * [io.github.enricof64.eri.messaggi.domain.mentionHighlightRanges]'s own doc). Re-resolving it
 * through a DIFFERENT name (a local contact match that differs from the bridge's own pushname,
 * say) would silently break that exact-substring match, for no benefit: there was never a raw id
 * to hide in the first place. Order-preserving, pill pairs first. */
fun JsonObject.mentionDisplayPairs(): List<Pair<String, String>> {
    val pillPairs = if (str("format") == "org.matrix.custom.html") {
        str("formatted_body")?.let { extractMatrixToPillPairs(it) } ?: emptyList()
    } else {
        emptyList()
    }
    val pillIds = pillPairs.mapTo(mutableSetOf()) { it.first }
    val extraFromMentions = (obj("m.mentions")?.get("user_ids") as? JsonArray)
        ?.mapNotNull { it.jsonPrimitive.contentOrNull }
        ?.filter { it !in pillIds }
        ?.map { it to it }
        ?: emptyList()
    return pillPairs + extraFromMentions
}

/** Builds an `m.room.message` `m.text` content for an outgoing message, optionally carrying one
 * or more "@" [mentions] (`userId` to the exact literal text already present in [plainBody] at
 * that mention's spot, e.g. `"@Marco"` — the composer inserts it that way, see
 * [io.github.enricof64.eri.messaggi.ui.ConversationScreen]'s own doc). Sends BOTH the modern
 * stable `m.mentions` key AND a `formatted_body` matrix.to pill per mention
 * (`format: "org.matrix.custom.html"`) — NOT redundant, and NOT just "send both to be safe":
 * verified live off mautrix-whatsapp's own source (`pkg/msgconv/from-matrix.go`,
 * `constructTextMessage` -> `parseText` -> `format.NewContext` walking `FormattedBody`'s own HTML
 * via `convertPill`), the bridge's outgoing-to-WhatsApp conversion reads `formatted_body`'s pills
 * ONLY — `content.Mentions`/`m.mentions.user_ids` alone, with NO pill, is never walked for a real
 * WhatsApp mention at all (it only reaches `parseText` as `allowed_mentions`, an ALLOW-LIST filter
 * applied to pills that DO exist — `convertPill` renders a pill back to plain `displayname` text,
 * no WhatsApp mention, if `allowed_mentions != nil` and the pill's own mxid is NOT in it). So:
 *  - the pill is REQUIRED — without it, [plainBody]'s own literal "@Marco" text reaches WhatsApp
 *    completely unprocessed (no real mention, no highlight on the recipient's end at all);
 *  - `m.mentions.user_ids` is sent anyway for two reasons: it is the modern spec-correct way
 *    every other Matrix client's own notification routing expects an intentional mention to be
 *    marked, and listing the SAME ids as the pills (never a subset) means it can only ever ALLOW
 *    them through the bridge's own filter above, never accidentally suppress one.
 * [mentions] is deduplicated by userId before building either field. Never changes the payload
 * shape when [mentions] is empty — plain `{"msgtype":"m.text","body":...}`, identical to the
 * pre-this-feature behaviour. NOT verified against a real WhatsApp round-trip (does the
 * recipient's phone actually show a real `@` notification) — that needs a real device, same
 * honest limit as every other bridge-dependent feature in this module; see the PR description. */
fun mentionMessageContent(plainBody: String, mentions: List<Pair<String, String>>): JsonObject {
    if (mentions.isEmpty()) {
        return buildJsonObject {
            put("msgtype", "m.text")
            put("body", plainBody)
        }
    }
    val distinct = mentions.distinctBy { it.first }
    var html = htmlEscapeMention(plainBody)
    for ((userId, displayText) in distinct) {
        val escapedText = htmlEscapeMention(displayText)
        html = html.replace(escapedText, "<a href=\"https://matrix.to/#/$userId\">$escapedText</a>")
    }
    return buildJsonObject {
        put("msgtype", "m.text")
        put("body", plainBody)
        put("format", "org.matrix.custom.html")
        put("formatted_body", html)
        putJsonObject("m.mentions") {
            put("user_ids", buildJsonArray { distinct.forEach { add(it.first) } })
        }
    }
}

/** [content] turned into a Matrix reply to [target]: adds `m.relates_to.m.in_reply_to.event_id`
 * and the replied sender to `m.mentions.user_ids` (spec: a reply notifies its author; the list is
 * kept a SUPERSET of any pill ids already there, because mautrix-whatsapp treats it as an
 * allow-list for pills). NO `> ` body fallback and no `rel_type`: mautrix-whatsapp/-gmessages read
 * only `in_reply_to.event_id` and fetch the quoted event themselves, and mautrix-go's portal code
 * does not strip a fallback from the outgoing body, so one would leak into the WhatsApp text (and
 * Matrix v1.13 removed fallbacks anyway). A null [target] returns [content] unchanged. */
fun withReplyTo(content: JsonObject, target: io.github.enricof64.eri.messaggi.domain.ReplyTarget?): JsonObject {
    if (target == null) return content
    val existing = (content.obj("m.mentions")?.get("user_ids") as? JsonArray)
        ?.mapNotNull { it.jsonPrimitive.contentOrNull } ?: emptyList()
    val ids = (existing + target.senderId).distinct()
    return buildJsonObject {
        for ((k, v) in content) if (k != "m.relates_to" && k != "m.mentions") put(k, v)
        putJsonObject("m.relates_to") {
            putJsonObject("m.in_reply_to") { put("event_id", target.eventId) }
        }
        putJsonObject("m.mentions") { put("user_ids", buildJsonArray { ids.forEach { add(it) } }) }
    }
}

private fun htmlEscapeMention(s: String): String =
    s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("\"", "&quot;")
