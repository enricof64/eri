package io.github.enricof64.eri.messaggi.domain

import io.github.enricof64.eri.messaggi.data.MatrixEvent
import io.github.enricof64.eri.messaggi.data.SyncResponse
import io.github.enricof64.eri.messaggi.data.obj
import io.github.enricof64.eri.messaggi.data.str

/**
 * Folds `/sync` batches into a chat-list + per-room timeline. Pure and
 * synchronous on purpose (no coroutines, no Android types) so it is testable
 * with plain constructed DTOs or captured JSON, without a running server.
 *
 * A room only shows up in [rooms] once it has an `m.bridge` (or the older
 * `uk.half-shot.bridge`) state event with a `protocol.id` — that is exactly
 * the discriminator mautrix-whatsapp/mautrix-gmessages set on a bridged
 * portal, and exactly what a bridge's own 1:1 management room (used for bot
 * commands like `login`/`help`) never has. Verified against the live rooms
 * on the live homeserver on 2026-11-09.
 */
class RoomAccumulator(private val myUserId: String) {
    private val rooms = LinkedHashMap<String, RoomState>()

    private class RoomState {
        var name: String? = null
        var isPortal: Boolean = false
        var source: RoomSource = RoomSource.OTHER
        var avatarMxc: String? = null
        var unreadCount: Int = 0
        var backfillToken: String? = null
        val members: MutableMap<String, String> = mutableMapOf()
        // ascending by timestamp, deduplicated by eventId.
        val messages: MutableList<ChatMessage> = mutableListOf()
    }

    fun applySync(sync: SyncResponse) {
        val joined = sync.rooms?.join ?: return
        for ((roomId, jr) in joined) {
            val st = rooms.getOrPut(roomId) { RoomState() }
            jr.state?.events?.forEach { applyEvent(roomId, st, it) }
            jr.timeline?.events?.forEach { applyEvent(roomId, st, it) }
            // Only set once: the first page back from here is the oldest point this
            // client has ever seen for the room, whether that came from the initial
            // full sync or from a later limited one.
            if (st.backfillToken == null) jr.timeline?.prevBatch?.let { st.backfillToken = it }
            jr.unreadNotifications?.let { st.unreadCount = it.notificationCount }
        }
    }

    private fun applyEvent(roomId: String, st: RoomState, ev: MatrixEvent) {
        when (ev.type) {
            "m.room.name" -> ev.content.str("name")?.let { st.name = it }
            "m.room.avatar" -> ev.content.str("url")?.let { st.avatarMxc = it }
            "m.bridge", "uk.half-shot.bridge" -> {
                val protocolId = ev.content.obj("protocol")?.str("id")
                if (protocolId != null) {
                    st.isPortal = true
                    st.source = RoomSource.fromProtocolId(protocolId)
                }
            }
            "m.room.member" -> {
                val uid = ev.stateKey ?: return
                val membership = ev.content.str("membership")
                if (membership == "leave" || membership == "ban") {
                    st.members.remove(uid)
                } else {
                    st.members[uid] = ev.content.str("displayname") ?: uid
                }
            }
            "m.room.message" -> addMessage(roomId, st, ev)
        }
    }

    private fun addMessage(roomId: String, st: RoomState, ev: MatrixEvent) {
        val eventId = ev.eventId ?: return
        val sender = ev.sender ?: return
        val body = ev.content.str("body") ?: return
        if (st.messages.any { it.eventId == eventId }) return
        val name = st.members[sender] ?: sender
        val msg = ChatMessage(eventId, roomId, sender, name, body, ev.originServerTs, mine = sender == myUserId)
        st.messages += msg
        st.messages.sortBy { it.timestampMillis }
    }

    /** Older history from `GET /rooms/{id}/messages?dir=b`: merged in, same dedup rule. [nextToken]
     * is that call's `end`, the token to pass next time (null = no older page follows). */
    fun prependHistory(roomId: String, older: List<ChatMessage>, nextToken: String?) {
        val st = rooms.getOrPut(roomId) { RoomState() }
        val known = st.messages.mapTo(HashSet()) { it.eventId }
        st.messages += older.filter { it.eventId !in known }
        st.messages.sortBy { it.timestampMillis }
        st.backfillToken = nextToken
    }

    /** The token for the next «load older» page, or null if the room is unknown / exhausted. */
    fun backfillToken(roomId: String): String? = rooms[roomId]?.backfillToken

    /** The unified, chronological chat list (newest first): every known bridged portal. */
    fun rooms(): List<ChatRoom> =
        rooms.entries
            .filter { it.value.isPortal }
            .map { (id, st) -> ChatRoom(id, st.name ?: id, st.source, st.avatarMxc, st.messages.lastOrNull(), st.unreadCount) }
            .sortedByDescending { it.sortTimestamp }

    fun messagesFor(roomId: String): List<ChatMessage> = rooms[roomId]?.messages?.toList() ?: emptyList()

    fun markRead(roomId: String) {
        rooms[roomId]?.unreadCount = 0
    }
}
