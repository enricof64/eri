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
 * media rendering yet — a photo/file still shows as a line with its filename). */
data class ChatMessage(
    val eventId: String,
    val roomId: String,
    val sender: String,
    /** Display name of [sender] at the time this was read, falling back to the raw MXID. */
    val senderName: String,
    val body: String,
    val timestampMillis: Long,
    val mine: Boolean,
)

/** One unified chat-list entry: a bridged portal room, never a bridge's own management room. */
data class ChatRoom(
    val roomId: String,
    val displayName: String,
    val source: RoomSource,
    val avatarMxc: String? = null,
    val lastMessage: ChatMessage? = null,
    val unreadCount: Int = 0,
) {
    /** Sort key for the unified chronological list: rooms with no message yet sink to the bottom. */
    val sortTimestamp: Long get() = lastMessage?.timestampMillis ?: 0L
}
