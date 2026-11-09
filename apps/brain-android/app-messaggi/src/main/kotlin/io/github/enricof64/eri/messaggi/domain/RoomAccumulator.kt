package io.github.enricof64.eri.messaggi.domain

import io.github.enricof64.eri.messaggi.data.MatrixEvent
import io.github.enricof64.eri.messaggi.data.SyncResponse
import io.github.enricof64.eri.messaggi.data.newContent
import io.github.enricof64.eri.messaggi.data.obj
import io.github.enricof64.eri.messaggi.data.redactedEventId
import io.github.enricof64.eri.messaggi.data.relType
import io.github.enricof64.eri.messaggi.data.relatesToEventId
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
 *
 * Each bridged account also owns a Matrix *space* (one `m.space.child` parent
 * room per login, verified on the live server: "WhatsApp (+33...)", "WhatsApp
 * (+39...)", "Google Messages (...)"). [categories] discovers those from the
 * sync stream itself — nothing is hard-coded — so a future bridge (Instagram,
 * Messenger, ...) shows up as its own category automatically, with no code
 * change here.
 */
class RoomAccumulator(private val myUserId: String) {
    private val rooms = LinkedHashMap<String, RoomState>()

    /** childRoomId -> set of space roomIds it is currently an `m.space.child` of. A room leaves a
     * space when the corresponding state event's content goes empty (the Matrix convention for
     * retracting a state relation), so this is kept in sync both ways, not just added to. */
    private val spaceMemberships = LinkedHashMap<String, MutableSet<String>>()

    private class RoomState {
        var name: String? = null
        var isPortal: Boolean = false
        var isSpace: Boolean = false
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
            "m.room.create" -> if (ev.content.str("type") == "m.space") st.isSpace = true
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
            // State on the SPACE room (roomId here), keyed by the child room id. Empty content
            // retracts the relation (Matrix convention), a non-empty one (normally `{"via":[...]}`)
            // asserts it.
            "m.space.child" -> {
                val childId = ev.stateKey ?: return
                val set = spaceMemberships.getOrPut(childId) { mutableSetOf() }
                if (ev.content.isNotEmpty()) set += roomId else set -= roomId
            }
            "m.room.redaction" -> {
                val target = ev.redactedEventId ?: return
                st.messages.removeAll { it.eventId == target }
            }
            "m.room.message" -> addOrEditMessage(roomId, st, ev)
        }
    }

    private fun addOrEditMessage(roomId: String, st: RoomState, ev: MatrixEvent) {
        // An edit (`m.replace`) folds its `m.new_content` into the original message in place; it
        // is never appended as a new bubble (its own fallback body, e.g. "* corrected text", would
        // otherwise show up as a confusing extra line — this is what showed up as empty-looking
        // grey bubbles in the field, on messages WhatsApp decrypts a moment after delivery).
        if (ev.content.relType() == "m.replace") {
            val targetId = ev.content.relatesToEventId() ?: return
            val newContent = ev.content.newContent() ?: return
            val newBody = newContent.str("body") ?: return
            val idx = st.messages.indexOfFirst { it.eventId == targetId }
            if (idx >= 0) {
                // The edit's own msgtype wins too (verified on the live server: a bridge turns a
                // plain-text placeholder into "m.notice" once it gives up re-fetching the real
                // media) — the original event's timestamp is kept as-is on purpose: an edit
                // applied during a backfill/resync is itself timestamped "now" by the bridge, and
                // treating that as the message's time is exactly what made stale "Failed to
                // bridge..." lines sort to the top of the chat list with today's time.
                val msgtype = newContent.str("msgtype") ?: st.messages[idx].msgtype
                st.messages[idx] = st.messages[idx].copy(body = newBody, edited = true, msgtype = msgtype)
            }
            return
        }
        val eventId = ev.eventId ?: return
        val sender = ev.sender ?: return
        val body = ev.content.str("body") ?: return
        if (st.messages.any { it.eventId == eventId }) return
        val name = st.members[sender] ?: sender
        val msgtype = ev.content.str("msgtype") ?: "m.text"
        val msg = ChatMessage(eventId, roomId, sender, name, body, ev.originServerTs, mine = sender == myUserId, msgtype = msgtype)
        st.messages += msg
        st.messages.sortBy { it.timestampMillis }
    }

    /** Best available name for a room: its bridge-set `m.room.name` if there is one, otherwise the
     * display name of the one other member — covers 1:1 DMs the bridge set no room name for.
     * Known limit (see module README): if the bridge has not learned a contact name either, this
     * still falls back to the ghost's own fallback name (usually the raw phone number). */
    private fun displayNameFor(roomId: String, st: RoomState): String {
        st.name?.takeIf { it.isNotBlank() }?.let { return it }
        st.members.entries.firstOrNull { it.key != myUserId }?.let { return it.value }
        return roomId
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

    /** The unified, chronological chat list (newest first): every known bridged portal. A
     * bridge/system notice (`m.notice`, e.g. "Failed to bridge photo") is never shown as the
     * preview nor used for the sort order: it is not something either side of the conversation
     * said, and — unlike a real message — a bridge can emit one well after the fact (editing a
     * years-old placeholder once it gives up re-fetching the media), which would otherwise sort
     * that whole conversation to the top with today's time for a message nobody actually sent
     * today. Falls back to the last notice only if a room genuinely has nothing else yet. */
    fun rooms(): List<ChatRoom> =
        rooms.entries
            .filter { it.value.isPortal }
            .map { (id, st) ->
                val categories = spaceMemberships[id].orEmpty()
                    .mapNotNull { spaceId -> rooms[spaceId]?.takeIf { it.isSpace }?.name }
                    .toSet()
                val preview = st.messages.lastOrNull { it.msgtype != "m.notice" } ?: st.messages.lastOrNull()
                ChatRoom(id, displayNameFor(id, st), st.source, st.avatarMxc, preview, st.unreadCount, categories)
            }
            .sortedByDescending { it.sortTimestamp }

    /** Every discovered account/bridge category (one per Matrix space seen so far), sorted for a
     * stable panel order. Driven entirely by what the homeserver actually sent — see the class doc. */
    fun categories(): List<String> = rooms.values.filter { it.isSpace }.mapNotNull { it.name }.distinct().sorted()

    fun messagesFor(roomId: String): List<ChatMessage> = rooms[roomId]?.messages?.toList() ?: emptyList()

    fun markRead(roomId: String) {
        rooms[roomId]?.unreadCount = 0
    }
}
