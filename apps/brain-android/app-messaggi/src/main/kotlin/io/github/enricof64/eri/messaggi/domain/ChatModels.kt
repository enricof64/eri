package io.github.enricof64.eri.messaggi.domain

/** Which bridge a room comes from, read from its `m.bridge` state event's `protocol.id`. */
enum class RoomSource {
    WHATSAPP,
    SMS_RCS,
    OTHER,
    ;

    companion object {
        /** `protocol.id` as mautrix sets it: "whatsapp" or "gmessages". */
        fun fromProtocolId(id: String?): RoomSource = when (id) {
            "whatsapp" -> WHATSAPP
            "gmessages" -> SMS_RCS
            else -> OTHER
        }
    }
}

/** A message inside a room, already resolved to plain text for the MVP (see README: no inline
 * media rendering yet — a photo/file still shows as a line with its filename, picked by [msgtype]).
 *
 * [mine] is `sender == <this account's own MXID>`. Double-puppeting was enabled server-side on
 * both bridges on 2026-11-09 (verified live: hundreds of own-account-sender messages per hour in
 * Postgres since the re-pair) — a message Enrico sends from his own phone now arrives
 * with `sender` already set to his real Matrix account, so [mine] is correct with no
 * ghost-matching heuristics needed. History from before the re-pair can still show `mine = false`
 * for his own old messages; that is expected residual history, not a bug (P3 punch list point 5). */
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
) {
    /** Sort key for the unified chronological list: rooms with no message yet sink to the bottom. */
    val sortTimestamp: Long get() = lastMessage?.timestampMillis ?: 0L
}
