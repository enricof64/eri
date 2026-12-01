// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.store

/**
 * One open SQLite database, as the stores see it: run a statement, read rows, group writes in a
 * transaction. Nothing else. The SQL strings are the ones the Android apps have always run, so a
 * database file written by an installed app opens unchanged on either platform (SPEC §210).
 *
 * Android implements it over the framework `SQLiteDatabase` (the engine that wrote the installed
 * files); iOS over the system SQLite. Implementations are safe to call from several threads.
 */
interface SqlDb {
    /** Runs one statement that returns no rows. [args]: null, String, Long, Int or Boolean (stored as 0/1). */
    fun execute(sql: String, vararg args: Any?)

    /** Runs a query; [args] are bound as text (SQLite applies the column's affinity), [map] reads each row. */
    fun <T> query(sql: String, args: List<String> = emptyList(), map: (SqlRow) -> T): List<T>

    /** Runs [block] in a transaction: committed when it returns, rolled back when it throws. Nesting joins the outer one. */
    fun <T> transaction(block: () -> T): T

    fun close()
}

/** One result row, columns read by name (`SELECT n.*` yields unqualified names). */
interface SqlRow {
    fun isNull(column: String): Boolean
    fun string(column: String): String
    fun long(column: String): Long
    fun int(column: String): Int = long(column).toInt()
}

fun SqlRow.stringOrNull(column: String): String? = if (isNull(column)) null else string(column)
fun SqlRow.longOrNull(column: String): Long? = if (isNull(column)) null else long(column)

/**
 * The schema of one database file and its migrations. [version] is the file's `PRAGMA user_version`;
 * the platform layer calls [create] on a new file (version 0) and [upgrade] on an older one, both
 * inside one transaction that then stores [version] — exactly what Android's `SQLiteOpenHelper` does.
 * A file with a HIGHER version than [version] is refused (never opened, never modified).
 */
interface DbSchema {
    val version: Int
    /** Journal mode WAL, as the notes database has always been opened. */
    val wal: Boolean get() = false
    fun create(db: SqlDb)
    fun upgrade(db: SqlDb, oldVersion: Int, newVersion: Int)
}
