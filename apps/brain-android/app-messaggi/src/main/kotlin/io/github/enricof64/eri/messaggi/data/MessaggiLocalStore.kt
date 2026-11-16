package io.github.enricof64.eri.messaggi.data

import android.content.Context
import io.github.enricof64.eri.messaggi.domain.ChatMessage
import io.github.enricof64.eri.messaggi.domain.RoomExport
import io.github.enricof64.eri.messaggi.domain.RoomSnapshot
import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.store.MessaggiSchema
import io.github.enricof64.eri.store.openAndroidSqlDb

/** The cache database on Android: the shared [MessaggiDatabase] over the framework helper that has
 * always written `messaggi.db` in the app's `databases/` folder (same name, same versions, SPEC §210). */
fun MessaggiDatabase(context: Context): MessaggiDatabase = MessaggiDatabase(openAndroidSqlDb(context, "messaggi.db", MessaggiSchema))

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
