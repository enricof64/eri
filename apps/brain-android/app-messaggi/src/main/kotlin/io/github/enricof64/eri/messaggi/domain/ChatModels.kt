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
 * [mine] is `sender == <this account's own MXID>`. Known limit (verified against the live
 * server, 2026-11-09): with no double-puppeting configured on the bridges, a message Enrico
 * sends from his own phone arrives with `sender` set to his *bridge ghost* in that room, not his
 * Matrix account — so it is marked `mine = false` until double-puppeting is enabled server-side
 * (tracked separately; do not work around this with ghost-matching heuristics here). */
data class ChatMessage(
    val eventId: String,
    val roomId: String,
    val sender: String,
    /** Display name of [sender] at the time this was read, falling back to the raw MXID. */
    val senderName: String,
    val body: String,
    val timestampMillis: Long,
    val mine: Boolean,
    /** `content.msgtype`, e.g. `"m.text"`, `"m.image"`, `"m.notice"` (a bridge/system line). */
    val msgtype: String = "m.text",
    /** True once an `m.replace` edit has been folded into [body] (see [RoomAccumulator]). */
    val edited: Boolean = false,
)

/** One unified chat-list entry: a bridged portal room, never a bridge's own management room. */
data class ChatRoom(
    val roomId: String,
    val displayName: String,
    val source: RoomSource,
    val avatarMxc: String? = null,
    val lastMessage: ChatMessage? = null,
    val unreadCount: Int = 0,
    /** Display names of the Matrix spaces (one per bridged account, e.g. "WhatsApp (+33...)")
     * this room is a child of. A shared group room can belong to more than one account's space,
     * so this is a set, not a single value — see [RoomAccumulator.categories]. */
    val categories: Set<String> = emptySet(),
) {
    /** Sort key for the unified chronological list: rooms with no message yet sink to the bottom. */
    val sortTimestamp: Long get() = lastMessage?.timestampMillis ?: 0L
}
