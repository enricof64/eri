// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.core.sync.offline

import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.store.DbSchema
import io.github.enricof64.eri.store.SqlDb
import kotlin.io.encoding.Base64
import kotlin.io.encoding.ExperimentalEncodingApi

/**
 * Where the pocket pack of each profile lives on the device. ONE pack per profile: a profile's pack is never read for another
 * (the profile id is the key and the cipher's associated data), and [wipe] is what sign-out calls.
 * A cache of the server, never a source of truth: whatever cannot be read comes back as null and the next pull refills it.
 */
interface OfflinePackStore {
    suspend fun load(profileId: String): StoredPack?
    suspend fun save(profileId: String, stored: StoredPack)

    /** Sign-out: the pack and its key are gone for good. */
    suspend fun wipe(profileId: String)
}

/** The store's database: one table, the pack sealed in `box` (base64 of a [PayloadCipher] box), never the plaintext. */
object OfflinePackSchema : DbSchema {
    override val version = 1

    /** The file the hosts open (a new name: nothing older to migrate). */
    const val FILE = "offline-pack.v1.db"

    override fun create(db: SqlDb) {
        db.execute("CREATE TABLE pack (profile_id TEXT PRIMARY KEY NOT NULL, box TEXT NOT NULL, saved_at INTEGER NOT NULL)")
    }

    // disposable cache: a change of schema drops it and the next pull fills it again
    override fun upgrade(db: SqlDb, oldVersion: Int, newVersion: Int) {
        db.execute("DROP TABLE IF EXISTS pack")
        create(db)
    }
}

/**
 * [OfflinePackStore] on SQLite sealed with one [PayloadCipher] per profile (Android Keystore AES-GCM / iOS Keychain
 * encrypt-then-MAC): [cipherFor] gives the cipher of a profile, and [wipe] deletes the row AND that profile's key, so a copy
 * of the file is unreadable afterwards. Best effort like every cache: a failing database is a miss or a skipped write.
 */
@OptIn(ExperimentalEncodingApi::class)
class SqlOfflinePackStore(
    private val db: SqlDb,
    private val cipherFor: (profileId: String) -> PayloadCipher,
) : OfflinePackStore {
    override suspend fun load(profileId: String): StoredPack? = try {
        val sealed = db.query("SELECT box FROM pack WHERE profile_id = ?", listOf(profileId)) { it.string("box") }.firstOrNull()
        sealed?.let { open(profileId, it) }
    } catch (e: Exception) {
        null
    }

    private fun open(profileId: String, sealed: String): StoredPack? {
        val plain = runCatching { cipherFor(profileId).decrypt(Base64.decode(sealed), profileId.encodeToByteArray()) }.getOrNull()
        // unreadable (key lost, row tampered with): a miss, and the row goes so it is not tried again
        val stored = plain?.let { runCatching { BrainJson.decodeFromString(StoredPack.serializer(), it.decodeToString()) }.getOrNull() }
        if (stored == null) runCatching { db.execute("DELETE FROM pack WHERE profile_id = ?", profileId) }
        return stored
    }

    override suspend fun save(profileId: String, stored: StoredPack) {
        try {
            val json = BrainJson.encodeToString(StoredPack.serializer(), stored).encodeToByteArray()
            val sealed = Base64.encode(cipherFor(profileId).encrypt(json, profileId.encodeToByteArray()))
            db.execute("INSERT OR REPLACE INTO pack (profile_id, box, saved_at) VALUES (?, ?, ?)", profileId, sealed, stored.savedAtMs)
        } catch (e: Exception) {
            // skipped write: the screens keep what they have, the next pull tries again
        }
    }

    override suspend fun wipe(profileId: String) {
        runCatching { db.execute("DELETE FROM pack WHERE profile_id = ?", profileId) }
        runCatching { cipherFor(profileId).destroyKey() }
    }
}

/** In memory, for tests and previews. */
class InMemoryOfflinePackStore : OfflinePackStore {
    private val packs = HashMap<String, StoredPack>()
    override suspend fun load(profileId: String): StoredPack? = packs[profileId]
    override suspend fun save(profileId: String, stored: StoredPack) { packs[profileId] = stored }
    override suspend fun wipe(profileId: String) { packs.remove(profileId) }
}
