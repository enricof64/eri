package io.github.enricof64.eri.messaggi.data

import android.content.ContentValues
import android.content.Context
import android.database.sqlite.SQLiteDatabase
import android.database.sqlite.SQLiteOpenHelper
import io.github.enricof64.eri.messaggi.domain.ChatMessage
import io.github.enricof64.eri.messaggi.domain.RoomExport
import io.github.enricof64.eri.messaggi.domain.RoomSnapshot
import io.github.enricof64.eri.shared.model.BrainJson

/** One room's row-shaped write for [MessaggiDatabase.writeBatch]: its `room` row's JSON blob, and
 * the full replacement list for its `message` rows (delete-then-reinsert — see that method's
 * doc). */
internal data class StoredRoom(val stateJson: String, val messages: List<StoredMessage>)

internal data class StoredMessage(val eventId: String, val timestampMillis: Long, val json: String)

/**
 * The on-device cache behind "persistenza locale" (show cached chats immediately on launch, sync
 * in the background — see `MatrixSyncEngine.start`'s doc): plain `android.database.sqlite`
 * (framework API, already on every Android device — no new Gradle dependency, so nothing to add
 * to the version catalog or THIRD_PARTY_NOTICES.md), not Room/SQLDelight. [RoomAccumulator] stays
 * the single in-memory source of truth; this is a dumb load-once / write-behind store underneath
 * it, never queried with DAOs or observed as a Flow — exactly the part of Room's value proposition
 * that does not apply here, for the added build-time cost (KSP, which this build does not use
 * anywhere yet) of pulling it in for a two-table schema.
 *
 * Deliberately "dumb" (strings in, strings out, no business logic) on purpose: it needs no test of
 * its own (there is no Robolectric in this module — see its test `build.gradle.kts` — so an
 * Android-framework-dependent class cannot run as a JVM unit test anyway). Everything worth
 * testing (the round trip of [RoomSnapshot]/[ChatMessage] through a restart) is already covered by
 * `RoomAccumulatorTest`'s `drainDirty`/`restore` tests, which exercise the exact objects this class
 * only ever serializes to/from JSON without looking inside.
 */
class MessaggiDatabase(context: Context) : SQLiteOpenHelper(context, DB_NAME, null, DB_VERSION) {
    override fun onCreate(db: SQLiteDatabase) {
        db.execSQL("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        db.execSQL("CREATE TABLE room (room_id TEXT PRIMARY KEY, state_json TEXT NOT NULL)")
        db.execSQL(
            "CREATE TABLE message (room_id TEXT NOT NULL, event_id TEXT NOT NULL, ts INTEGER NOT NULL, " +
                "json TEXT NOT NULL, PRIMARY KEY (room_id, event_id))",
        )
        db.execSQL("CREATE INDEX message_room_ts ON message(room_id, ts)")
    }

    // The cache is disposable: it is always rebuilt from a full `/sync` whenever it's missing or
    // belongs to a different account (see MessaggiLocalStore.load's doc) — a future schema change
    // just drops everything and starts over, never a real migration.
    override fun onUpgrade(db: SQLiteDatabase, oldVersion: Int, newVersion: Int) {
        db.execSQL("DROP TABLE IF EXISTS meta")
        db.execSQL("DROP TABLE IF EXISTS room")
        db.execSQL("DROP TABLE IF EXISTS message")
        onCreate(db)
    }

    fun readMetaUserId(): String? = readMeta(KEY_USER_ID)
    fun readMetaNextBatch(): String? = readMeta(KEY_NEXT_BATCH)

    private fun readMeta(key: String): String? =
        readableDatabase.query("meta", arrayOf("value"), "key = ?", arrayOf(key), null, null, null).use {
            if (it.moveToFirst()) it.getString(0) else null
        }

    fun readRoomStateJsons(): Map<String, String> {
        val out = mutableMapOf<String, String>()
        readableDatabase.query("room", arrayOf("room_id", "state_json"), null, null, null, null, null).use {
            while (it.moveToNext()) out[it.getString(0)] = it.getString(1)
        }
        return out
    }

    /** Every cached message, grouped by room, oldest first within each group (matches
     * `RoomState.messages`' own invariant — see [MessaggiLocalStore.load]). */
    fun readMessageJsonsByRoom(): Map<String, List<String>> {
        val out = linkedMapOf<String, MutableList<String>>()
        readableDatabase.query("message", arrayOf("room_id", "json"), null, null, null, null, "room_id, ts").use {
            while (it.moveToNext()) out.getOrPut(it.getString(0)) { mutableListOf() } += it.getString(1)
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
    internal fun writeBatch(userId: String, nextBatch: String, rooms: Map<String, StoredRoom>) {
        val db = writableDatabase
        db.beginTransaction()
        try {
            db.insertWithOnConflict("meta", null, metaRow(KEY_USER_ID, userId), SQLiteDatabase.CONFLICT_REPLACE)
            db.insertWithOnConflict("meta", null, metaRow(KEY_NEXT_BATCH, nextBatch), SQLiteDatabase.CONFLICT_REPLACE)
            for ((roomId, room) in rooms) {
                db.insertWithOnConflict(
                    "room", null,
                    ContentValues(2).apply { put("room_id", roomId); put("state_json", room.stateJson) },
                    SQLiteDatabase.CONFLICT_REPLACE,
                )
                db.delete("message", "room_id = ?", arrayOf(roomId))
                for (msg in room.messages) {
                    db.insertWithOnConflict(
                        "message", null,
                        ContentValues(4).apply {
                            put("room_id", roomId); put("event_id", msg.eventId)
                            put("ts", msg.timestampMillis); put("json", msg.json)
                        },
                        SQLiteDatabase.CONFLICT_REPLACE,
                    )
                }
            }
            db.setTransactionSuccessful()
        } finally {
            db.endTransaction()
        }
    }

    /** Wipes every cached row (logout — a signed-out device must not keep another session's
     * message content around — and a cross-account mismatch in [MessaggiLocalStore.load]). */
    fun clear() {
        val db = writableDatabase
        db.delete("message", null, null)
        db.delete("room", null, null)
        db.delete("meta", null, null)
    }

    private fun metaRow(key: String, value: String) = ContentValues(2).apply { put("key", key); put("value", value) }

    private companion object {
        const val DB_NAME = "messaggi.db"
        // Bumped to 2 (swipe-actions round): `RoomSnapshot` gained `archived`/`muted`/
        // `myPowerLevel`/`sendMessageRequiredLevel`, all derived from state/account-data events
        // Matrix only RESENDS on change (`m.tag`, `m.room.power_levels`, `m.push_rules`) — a row
        // cached under version 1 would otherwise decode with every one of those at its default
        // (never archived, never a channel, never muted) and stay wrong until that room's state
        // happened to change again, which could be never. `onUpgrade`'s own doc already says to
        // just wipe and let the next full `/sync` repopulate everything correctly — see there.
        // Bumped to 3 (swipe-right-to-mark-unread round): `RoomSnapshot` gained
        // `manuallyMarkedUnread`, same reasoning — `m.marked_unread` is only resent on change.
        // Bumped to 4 ("@" mention avatar round): `RoomSnapshot` gained `memberAvatars` — a
        // member's `m.room.member` (which carries `avatar_url`) is, per `RoomState.names`'s own
        // doc, only resent ONCE PER CONNECTION LIFETIME under `lazy_load_members`, not resent on
        // every restart — a v3 row decoded under the new model would default every member's
        // avatar to "none" and an incremental `/sync` resumed from it would likely never repeat
        // those events, leaving the mention dropdown photo-less until something else (a room
        // rejoin, a membership change) happened to resend them. Same forced-full-resync fix as the
        // two bumps above.
        // Bumped to 5 (reaction round): `RoomSnapshot` gained `reactions` — an `m.reaction` event,
        // once seen, is likewise never resent by an unchanged incremental `/sync`. Same
        // forced-full-resync fix, with the same honest limit messages themselves already have: a
        // full `/sync` only returns each room's own recent timeline window, so a reaction on a
        // message outside that window is not recovered by this bump alone — only [loadOlder]'s own
        // backfill (which this round also feeds through `RoomAccumulator.putReaction`) can reach
        // further back.
        const val DB_VERSION = 5
        const val KEY_USER_ID = "user_id"
        const val KEY_NEXT_BATCH = "next_batch"
    }
}

/** JSON (de)serialization on top of the dumb [MessaggiDatabase] — the only place this module
 * reasons about *what* a cached row means. Uses [BrainJson] (the app's one lenient config:
 * `ignoreUnknownKeys`/`coerceInputValues`), so a [RoomSnapshot]/[ChatMessage] field added by a
 * later PR never breaks a row written by an older APK still installed on the device — it is just
 * decoded with that field at its default, same as any other BrainJson wire model. */
class MessaggiLocalStore(private val db: MessaggiDatabase) {

    data class CachedSync(val nextBatch: String, val rooms: List<RoomExport>)

    /** `null` when there is nothing to resume from: a brand-new install (point 4, migration — a
     * user upgrading from a version with no cache simply lands here and gets today's full-sync
     * behaviour, which already populates the cache as it goes), or a DIFFERENT Matrix account than
     * whatever this cache was last built for. In that second case the stale rows are wiped right
     * here, not left for later — so a re-login as someone else never leaves a previous account's
     * room content sitting on disk, even though nothing would currently read it. */
    fun load(userId: String): CachedSync? {
        val cachedUserId = db.readMetaUserId()
        val nextBatch = db.readMetaNextBatch()
        if (cachedUserId == null || nextBatch == null) return null
        if (cachedUserId != userId) {
            db.clear()
            return null
        }
        val messagesByRoom = db.readMessageJsonsByRoom()
        val rooms = db.readRoomStateJsons().mapNotNull { (roomId, stateJson) ->
            val snapshot = runCatching { BrainJson.decodeFromString(RoomSnapshot.serializer(), stateJson) }.getOrNull()
                ?: return@mapNotNull null
            val messages = messagesByRoom[roomId].orEmpty().mapNotNull {
                runCatching { BrainJson.decodeFromString(ChatMessage.serializer(), it) }.getOrNull()
            }
            RoomExport(snapshot, messages)
        }
        return CachedSync(nextBatch, rooms)
    }

    fun writeBatch(userId: String, nextBatch: String, dirty: List<RoomExport>) {
        val rooms = dirty.associate { export ->
            val stateJson = BrainJson.encodeToString(RoomSnapshot.serializer(), export.snapshot)
            val messages = export.messages.map {
                StoredMessage(it.eventId, it.timestampMillis, BrainJson.encodeToString(ChatMessage.serializer(), it))
            }
            export.snapshot.roomId to StoredRoom(stateJson, messages)
        }
        db.writeBatch(userId, nextBatch, rooms)
    }

    fun clear() = db.clear()
}
