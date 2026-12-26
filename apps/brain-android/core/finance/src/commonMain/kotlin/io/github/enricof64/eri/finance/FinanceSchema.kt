// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.finance

import io.github.enricof64.eri.store.DbSchema
import io.github.enricof64.eri.store.SqlDb
import io.github.enricof64.eri.store.longOrNull
import kotlin.io.encoding.Base64
import kotlin.io.encoding.ExperimentalEncodingApi

/**
 * The ERI Finance app's on-device database, version 2: ONE table, the last good payload of each screen as the server sent it
 * (the same thing [FinanceCache] holds in memory), SEALED: the `json` column holds base64 of a [PayloadCipher] box, never the
 * plaintext. It is a disposable cache of the server, never a source of truth: a schema change drops it and the next read fills
 * it again, so there is no data migration to get wrong.
 *
 * Version 1 stored the JSON in clear. Its files are not migrated, they are DELETED by the hosts (a new file name, [FILE_SUFFIX],
 * and the old files unlinked at start-up): dropping the table would leave the old plaintext in the file's free pages.
 *
 * Privacy: the file holds balances (encrypted), so the hosts also keep it OUT of every backup (Android `noBackupFilesDir` + no cloud
 * backup, iOS `NSURLIsExcludedFromBackupKey`) and delete file and key on sign-out. Nothing in this module logs a payload.
 */
object FinanceSchema : DbSchema {
    override val version = 2

    /** The cache files of this schema end like this; any other `.db` in the folder is a v1 (plaintext) file to delete. */
    const val FILE_SUFFIX = ".v2.db"

    override fun create(db: SqlDb) {
        // `key` is "<owner>|<path>?<query>" (see FinanceRepository): the owner is part of the key, so one profile never reads another's rows
        db.execute("CREATE TABLE payload (key TEXT PRIMARY KEY NOT NULL, json TEXT NOT NULL, saved_at INTEGER NOT NULL)")
        db.execute("CREATE TABLE meta (key TEXT PRIMARY KEY NOT NULL, value TEXT)")
    }

    // a cache: whatever an older file held is dropped and refetched (the hosts delete v1 files outright, see above)
    override fun upgrade(db: SqlDb, oldVersion: Int, newVersion: Int) {
        db.execute("DROP TABLE IF EXISTS payload")
        db.execute("DROP TABLE IF EXISTS meta")
        create(db)
    }
}

/** [FinanceCache] on SQLite ([FinanceSchema]); platform-neutral, the host opens the [SqlDb] (Android helper, iOS system SQLite). */
@OptIn(ExperimentalEncodingApi::class)
class SqlFinanceCache(private val db: SqlDb, private val cipher: PayloadCipher) : FinanceCache {
    // The cache is best effort: a failing or closed database (a sign-out closes it while a read may still be finishing) is a cache
    // miss or a skipped write, never a crash of a screen that has fresh data in hand.
    private inline fun <T> safely(fallback: T, block: () -> T): T = try { block() } catch (e: Exception) { fallback }

    override fun get(key: String): CachedPayload? = safely(null) {
        val row = db.query("SELECT json, saved_at FROM payload WHERE key = ?", listOf(key)) { r -> r.string("json") to (r.longOrNull("saved_at") ?: 0L) }.firstOrNull()
        row?.let { (sealed, savedAt) ->
            val plain = runCatching { cipher.decrypt(Base64.decode(sealed), key.encodeToByteArray()) }.getOrNull()
            // unreadable (the key was lost, the row was tampered with): a miss, and the row goes so it is not tried again
            if (plain == null) { db.execute("DELETE FROM payload WHERE key = ?", key); null } else CachedPayload(plain.decodeToString(), savedAt)
        }
    }

    override fun put(key: String, payload: CachedPayload) = safely(Unit) {
        val sealed = Base64.encode(cipher.encrypt(payload.json.encodeToByteArray(), key.encodeToByteArray()))
        db.execute("INSERT OR REPLACE INTO payload (key, json, saved_at) VALUES (?, ?, ?)", key, sealed, payload.savedAtMs)
    }

    override fun remove(key: String) = safely(Unit) { db.execute("DELETE FROM payload WHERE key = ?", key) }

    override fun clear() = safely(Unit) { db.execute("DELETE FROM payload") }

    /** Drops every payload of [owner] (a profile signed out) without touching the others. */
    fun forgetOwner(owner: String) = safely(Unit) {
        db.execute("DELETE FROM payload WHERE key LIKE ? ESCAPE '\\'", owner.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "|%")
    }

    fun close() = db.close()
}
