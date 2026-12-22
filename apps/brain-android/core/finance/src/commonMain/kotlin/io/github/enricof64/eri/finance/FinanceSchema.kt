// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.finance

import io.github.enricof64.eri.store.DbSchema
import io.github.enricof64.eri.store.SqlDb
import io.github.enricof64.eri.store.longOrNull

/**
 * The ERI Finance app's on-device database, version 1: ONE table, the last good payload of each screen as the server sent it
 * (the same thing [FinanceCache] holds in memory). It is a disposable cache of the server, never a source of truth: a schema
 * change drops it and the next read fills it again, so there is no data migration to get wrong.
 *
 * Privacy: the file holds balances, so the hosts keep it OUT of every backup (Android `noBackupFilesDir` + no cloud backup, iOS
 * `NSURLIsExcludedFromBackupKey`) and delete it on sign-out. Nothing in this module logs a payload.
 */
object FinanceSchema : DbSchema {
    override val version = 1

    override fun create(db: SqlDb) {
        // `key` is "<owner>|<path>?<query>" (see FinanceRepository): the owner is part of the key, so one profile never reads another's rows
        db.execute("CREATE TABLE payload (key TEXT PRIMARY KEY NOT NULL, json TEXT NOT NULL, saved_at INTEGER NOT NULL)")
        db.execute("CREATE TABLE meta (key TEXT PRIMARY KEY NOT NULL, value TEXT)")
    }

    // version 1 is the first: a later version drops and recreates `payload` here (it is a cache)
    override fun upgrade(db: SqlDb, oldVersion: Int, newVersion: Int) = Unit
}

/** [FinanceCache] on SQLite ([FinanceSchema]); platform-neutral, the host opens the [SqlDb] (Android helper, iOS system SQLite). */
class SqlFinanceCache(private val db: SqlDb) : FinanceCache {
    // The cache is best effort: a failing or closed database (a sign-out closes it while a read may still be finishing) is a cache
    // miss or a skipped write, never a crash of a screen that has fresh data in hand.
    private inline fun <T> safely(fallback: T, block: () -> T): T = try { block() } catch (e: Exception) { fallback }

    override fun get(key: String): CachedPayload? = safely(null) {
        db.query("SELECT json, saved_at FROM payload WHERE key = ?", listOf(key)) { r ->
            CachedPayload(r.string("json"), r.longOrNull("saved_at") ?: 0L)
        }.firstOrNull()
    }

    override fun put(key: String, payload: CachedPayload) = safely(Unit) {
        db.execute("INSERT OR REPLACE INTO payload (key, json, saved_at) VALUES (?, ?, ?)", key, payload.json, payload.savedAtMs)
    }

    override fun remove(key: String) = safely(Unit) { db.execute("DELETE FROM payload WHERE key = ?", key) }

    override fun clear() = safely(Unit) { db.execute("DELETE FROM payload") }

    /** Drops every payload of [owner] (a profile signed out) without touching the others. */
    fun forgetOwner(owner: String) = safely(Unit) {
        db.execute("DELETE FROM payload WHERE key LIKE ? ESCAPE '\\'", owner.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "|%")
    }

    fun close() = db.close()
}
