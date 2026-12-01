// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.data

import io.github.enricof64.eri.store.SqlDb
import io.github.enricof64.eri.store.SqlRow

/** One room's row-shaped write for [MessaggiDatabase.writeBatch]: its `room` row's JSON blob, and
 * the full replacement list for its `message` rows (delete-then-reinsert — see that method's
 * doc). */
data class StoredRoom(val stateJson: String, val messages: List<StoredMessage>)

data class StoredMessage(val eventId: String, val timestampMillis: Long, val json: String)

/**
 * The on-device cache behind "persistenza locale" (show cached chats immediately on launch, sync
 * in the background — see `MatrixSyncEngine.start`'s doc), on the shared SQL layer
 * ([io.github.enricof64.eri.store.SqlDb], schema [io.github.enricof64.eri.store.MessaggiSchema]) so
 * it runs on Android and iOS. `RoomAccumulator` stays the single in-memory source of truth; this
 * is a dumb load-once / write-behind store underneath it (strings in, strings out, no business
 * logic): the JSON meaning lives in `MessaggiLocalStore`.
 */
class MessaggiDatabase(private val db: SqlDb) {
    fun readMetaUserId(): String? = readMeta(KEY_USER_ID)
    fun readMetaNextBatch(): String? = readMeta(KEY_NEXT_BATCH)

    private fun readMeta(key: String): String? =
        db.query("SELECT value FROM meta WHERE key = ?", listOf(key)) { it.string("value") }.firstOrNull()

    fun readRoomStateJsons(): Map<String, String> {
        val out = mutableMapOf<String, String>()
        for ((id, json) in db.query("SELECT room_id, state_json FROM room") { it.string("room_id") to it.string("state_json") }) out[id] = json
        return out
    }

    /** Every cached message, grouped by room, oldest first within each group (matches
     * `RoomState.messages`' own invariant — see `MessaggiLocalStore.load`). */
    fun readMessageJsonsByRoom(): Map<String, List<String>> {
        val out = linkedMapOf<String, MutableList<String>>()
        for ((room, json) in db.query("SELECT room_id, json FROM message ORDER BY room_id, ts") { it.string("room_id") to it.string("json") }) {
            out.getOrPut(room) { mutableListOf() } += json
        }
        return out
    }

    /** One transaction: [userId]/[nextBatch] into `meta`, then — per room in [rooms] — replace its
     * `room` row and its FULL `message` row set (delete-then-reinsert, never a diff: a room's
     * message list here is small enough that this is both simpler and cheap enough, and it is what
     * makes a `limited`-sync reset or a redaction just as correct to persist as a plain append).
     * [nextBatch] is written even when [rooms] is empty (the common case on a quiet long-poll: no
     * room changed, but the resume point still has to move forward) — never left to a separate,
     * un-transacted write, so a crash between the two can never resume from a `since` token whose
     * matching room state was never saved. */
    fun writeBatch(userId: String, nextBatch: String, rooms: Map<String, StoredRoom>) {
        db.transaction {
            db.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", KEY_USER_ID, userId)
            db.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", KEY_NEXT_BATCH, nextBatch)
            for ((roomId, room) in rooms) {
                db.execute("INSERT OR REPLACE INTO room (room_id, state_json) VALUES (?, ?)", roomId, room.stateJson)
                db.execute("DELETE FROM message WHERE room_id = ?", roomId)
                for (msg in room.messages) {
                    db.execute(
                        "INSERT OR REPLACE INTO message (room_id, event_id, ts, json) VALUES (?, ?, ?, ?)",
                        roomId, msg.eventId, msg.timestampMillis, msg.json,
                    )
                }
            }
        }
    }

    /** Wipes every cached row (logout — a signed-out device must not keep another session's
     * message content around — and a cross-account mismatch in `MessaggiLocalStore.load`). */
    fun clear() {
        db.execute("DELETE FROM message")
        db.execute("DELETE FROM room")
        db.execute("DELETE FROM meta")
    }

    private companion object {
        const val KEY_USER_ID = "user_id"
        const val KEY_NEXT_BATCH = "next_batch"
    }
}
