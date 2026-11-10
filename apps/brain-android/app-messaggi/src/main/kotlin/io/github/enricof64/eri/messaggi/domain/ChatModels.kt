package io.github.enricof64.eri.messaggi.domain

/** Which bridge a room comes from, read from its `m.bridge` state event's `protocol.id`. */
enum class RoomSource {
    WHATSAPP,
    SMS_RCS,
    OTHER,
    ;

    companion object {
        /** `protocol.id` as mautrix sets it. Verified live in Postgres, 2026-11-10: the account's
         * own space (the "personal filtering space") carries the bare `"gmessages"` id, but every
         * actual portal room carries `"gmessages-rcs"` or `"gmessages-sms"` instead — the bare id
         * alone (the only thing this matched before this fix) classified every single SMS/RCS
         * portal as [OTHER], which silently broke the chat-list source badge (fell back to the
         * generic "Chat"/grey icon) for all of them; [categories]/[accounts] still worked because
         * those are driven by the *account space*'s own bridge event, never a portal's. */
        fun fromProtocolId(id: String?): RoomSource = when (id) {
            "whatsapp" -> WHATSAPP
            "gmessages", "gmessages-rcs", "gmessages-sms" -> SMS_RCS
            else -> OTHER
        }
    }
}

/** A message inside a room, already resolved to plain text for the MVP (see README: no inline
 * media rendering yet — a photo/file still shows as a line with its filename, picked by [msgtype]).
 *
 * [mine] is for DISPLAY only (which side of the conversation a bubble sits on) and is `true` for
 * `sender == <this account's own MXID>` **or** for one of Enrico's own WhatsApp-ghost ids — see
 * [RoomAccumulator.isOwnGhost]'s doc, which supersedes the earlier assumption in this file (the
 * one that follows was checked, and does NOT hold): double-puppeting is NOT broadly disabled —
 * verified in Postgres, `@enrico` is the sender of ~99% of his own portal messages — but a small,
 * still-active handful of specific 1:1 portals keep landing his own WhatsApp-sent messages on a
 * ghost of his own number instead, confirmed ongoing as of 2026-11-09 (ghost-sender timestamps
 * right up to the same day, interleaved with correctly-attributed ones in the very same room —
 * this is not stale pre-fix history). Matrix events are immutable, so this can only be corrected
 * for display, in the app; there is no bridge command that re-attributes a sender after the fact.
 *
 * For anything that actually needs Enrico's TRUE identity rather than the display fallback (e.g.
 * whether a message can be edited — only one he, not a ghost, can ever have the credentials for),
 * compare `sender` to the account's own MXID directly instead of trusting [mine]. */
data class ChatMessage(
    val eventId: String,
    val roomId: String,
    val sender: String,
    /** Display name of [sender]. Only trustworthy right after [RoomAccumulator.messagesFor] (or
     * the room list's preview) builds it — both resolve it fresh on every read via
     * [RoomAccumulator.resolveDisplayName], never a raw MXID, and never frozen at insert time so
     * a later contact match or bridge rename is picked up retroactively. */
    val senderName: String,
    val body: String,
    val timestampMillis: Long,
    val mine: Boolean,
    /** `content.msgtype`, e.g. `"m.text"`, `"m.image"`, `"m.notice"` (a bridge/system line). */
    val msgtype: String = "m.text",
    /** True once an `m.replace` edit has been folded into [body] (see [RoomAccumulator]). */
    val edited: Boolean = false,
    /** `content.url`: the `mxc://` location of the main file for `m.image`/`m.video`/`m.audio`/
     * `m.file`. Null for anything else, and also null for the rare media event the bridge sent
     * with no recognizable `url` at all (verified live on a handful of `m.video` events — the
     * UI then falls back to the same text placeholder it always had). */
    val mediaUrl: String? = null,
    /** `content.info.mimetype`. Verified live: sometimes a generic `"application/octet-stream"`
     * (a `m.video` event where the bridge never detected the real type) — callers that need to
     * know the real container should not trust this blindly, same caveat as upstream. */
    val mediaMimeType: String? = null,
    val mediaSizeBytes: Long? = null,
    /** `content.info.w`/`.h` — present for `m.image`, absent for `m.video` on this bridge
     * (verified live: never populated there) and for `m.audio`. */
    val mediaWidth: Int? = null,
    val mediaHeight: Int? = null,
    /** `content.info.duration`, milliseconds — present for `m.audio`, absent for `m.video` here. */
    val mediaDurationMillis: Long? = null,
    /** `content.org.matrix.msc3245.voice` key present (even as `{}`) — a voice note, not a plain
     * audio file attachment. Both bridges distinguish the two on sending (see
     * [io.github.enricof64.eri.messaggi.data.MatrixSyncEngine.sendAudio]'s doc). */
    val mediaIsVoice: Boolean = false,
    /** `content.geo_uri` for an `m.location` message, e.g. `"geo:45.123,7.654"`. Null for every
     * other msgtype. */
    val geoUri: String? = null,
)

/** One discovered account/bridge filter: a Matrix "personal filtering space" (one per bridged
 * login) — never a WhatsApp *community* space, those are excluded on purpose (see
 * [RoomAccumulator]). [id] is the stable key used for filtering ([ChatRoom.categories] and the
 * UI's `selectedCategory`); [label] is what Enrico sees. Both WhatsApp numbers keep their own
 * [id]/[label] (he wants to tell them apart), but every SMS/RCS login collapses onto one shared
 * id/label — splitting that by SIM would be a near-empty filter (verified: only 2 of 25 SMS/RCS
 * conversations use the IT number), so the UI only ever shows one unified "SMS/RCS" entry. */
data class ChatCategory(val id: String, val label: String, val source: RoomSource)

/** A WhatsApp/SMS-RCS login the "new chat" flow (P3 punch list point 2) can start a conversation
 * from — one per [ChatCategory]. [loginId] and [managementRoomId] are exactly what sending a
 * `start-chat` bot command needs (see [RoomAccumulator.accounts]): the bridge's own login id
 * (`fi.mau.receiver` in its `m.bridge` state event, omitted when the bridge has a single login)
 * and the bridge bot's 1:1 management room with Enrico. */
data class MessagingAccount(
    val categoryId: String,
    val label: String,
    val source: RoomSource,
    val loginId: String?,
    val managementRoomId: String?,
)

/** One unified chat-list entry: a bridged portal room — never a bridge's own management room,
 * and never a space (account or community) itself. */
data class ChatRoom(
    val roomId: String,
    val displayName: String,
    val source: RoomSource,
    val avatarMxc: String? = null,
    val lastMessage: ChatMessage? = null,
    val unreadCount: Int = 0,
    /** The account-space categories this room belongs to — directly, or transitively through a
     * WhatsApp community space (see [RoomAccumulator.accountCategoriesFor]: the community itself
     * never becomes a filter, but its chats still carry their account's category here). A shared
     * group room can belong to more than one account, so this is a set, not a single value. */
    val categories: Set<ChatCategory> = emptySet(),
    /** From an `m.tag`/`m.favourite` account-data event (P3 feedback point 2) — pinned rooms sort
     * first in [RoomAccumulator.rooms], ahead of the normal newest-first order. A plain Matrix
     * room tag, not a local-only flag, so it is visible from any other Matrix client too. */
    val pinned: Boolean = false,
    /** Best-effort bare phone number for the other party of a 1:1 room (P3 feedback point 3: tap
     * the title to open its native Android contact card). `null` whenever nothing the bridge
     * exposes over Matrix is phone-shaped for that contact — most commonly a WhatsApp contact
     * hidden behind a LID with no number anywhere in sight (see
     * [RoomAccumulator.otherPartyPhoneCandidate]'s doc) — the UI then does nothing, never guesses. */
    val contactPhoneCandidate: String? = null,
) {
    /** Sort key for the unified chronological list: rooms with no message yet sink to the bottom. */
    val sortTimestamp: Long get() = lastMessage?.timestampMillis ?: 0L
}
