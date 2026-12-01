// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.store

import androidx.sqlite.SQLiteConnection
import androidx.sqlite.SQLiteStatement
import androidx.sqlite.driver.NativeSQLiteDriver
import androidx.sqlite.execSQL
import kotlinx.cinterop.ExperimentalForeignApi
import platform.Foundation.NSFileManager
import platform.Foundation.NSRecursiveLock

/**
 * Opens (creating or migrating) the database file at [path] on the iOS system SQLite, doing what
 * Android's `SQLiteOpenHelper` does so the same file works on both: `user_version` 0 → [DbSchema.create],
 * lower → [DbSchema.upgrade], both in one transaction that then stores the new version; a HIGHER version
 * throws before anything is changed. The parent folder is created if missing.
 */
@OptIn(ExperimentalForeignApi::class)
fun openIosSqlDb(path: String, schema: DbSchema): SqlDb {
    val slash = path.lastIndexOf('/')
    if (slash > 0) NSFileManager.defaultManager.createDirectoryAtPath(path.substring(0, slash), true, null, null)
    val conn = NativeSQLiteDriver().open(path)
    val db = NativeSqlDb(conn)
    try {
        if (schema.wal) db.pragma("PRAGMA journal_mode=WAL")
        val current = db.query("PRAGMA user_version") { it.int("user_version") }.first()
        if (current > schema.version) throw IllegalStateException("database version $current is newer than ${schema.version}")
        if (current != schema.version) {
            db.transaction {
                if (current == 0) schema.create(db) else schema.upgrade(db, current, schema.version)
                db.execute("PRAGMA user_version = ${schema.version}")
            }
        }
    } catch (t: Throwable) {
        conn.close()
        throw t
    }
    return db
}

/** One connection, every call serialised by a recursive lock (a transaction body may call back into the db). */
private class NativeSqlDb(private val conn: SQLiteConnection) : SqlDb {
    private val lock = NSRecursiveLock()
    private var depth = 0

    private inline fun <T> locked(block: () -> T): T {
        lock.lock()
        try { return block() } finally { lock.unlock() }
    }

    /** A pragma that answers with a row (`journal_mode`): run it and drop the answer. */
    fun pragma(sql: String) = locked { conn.prepare(sql).use { it.step() } }

    override fun execute(sql: String, vararg args: Any?) = locked {
        conn.prepare(sql).use { st ->
            args.forEachIndexed { i, a ->
                when (a) {
                    null -> st.bindNull(i + 1)
                    is String -> st.bindText(i + 1, a)
                    is Long -> st.bindLong(i + 1, a)
                    is Int -> st.bindLong(i + 1, a.toLong())
                    is Boolean -> st.bindLong(i + 1, if (a) 1L else 0L)
                    else -> throw IllegalArgumentException("unsupported argument ${a::class}")
                }
            }
            st.step()
            Unit
        }
    }

    override fun <T> query(sql: String, args: List<String>, map: (SqlRow) -> T): List<T> = locked {
        conn.prepare(sql).use { st ->
            args.forEachIndexed { i, a -> st.bindText(i + 1, a) }
            val row = StatementRow(st)
            buildList { while (st.step()) add(map(row)) }
        }
    }

    override fun <T> transaction(block: () -> T): T = locked {
        if (depth > 0) return@locked block()
        conn.execSQL("BEGIN")
        depth++
        try {
            val out = block()
            conn.execSQL("COMMIT")
            out
        } catch (t: Throwable) {
            // Roll back, but never let a failed ROLLBACK hide the original error.
            runCatching { conn.execSQL("ROLLBACK") }
            throw t
        } finally {
            depth--
        }
    }

    override fun close() = locked { conn.close() }
}

private class StatementRow(private val st: SQLiteStatement) : SqlRow {
    private val index: Map<String, Int> by lazy { st.getColumnNames().withIndex().associate { it.value to it.index } }
    private fun i(column: String) = index[column] ?: throw IllegalArgumentException("no column $column")
    override fun isNull(column: String) = st.isNull(i(column))
    override fun string(column: String): String = st.getText(i(column))
    override fun long(column: String): Long = st.getLong(i(column))
}
