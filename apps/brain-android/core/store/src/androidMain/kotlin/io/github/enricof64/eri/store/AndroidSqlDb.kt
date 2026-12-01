// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.store

import android.content.Context
import android.database.Cursor
import android.database.sqlite.SQLiteDatabase
import android.database.sqlite.SQLiteOpenHelper

/**
 * Opens (creating or migrating) the database [name] — an absolute path, or a name inside the app's
 * `databases/` folder — through the framework's own `SQLiteOpenHelper`, exactly as the Android apps
 * always did: same file, same `user_version` bookkeeping, same engine (FTS4 included). The schema
 * and its migrations are [schema]'s; a file with a higher version than [DbSchema.version] is refused
 * by the helper (downgrade throws), never touched.
 */
fun openAndroidSqlDb(context: Context, name: String, schema: DbSchema): SqlDb {
    val helper = object : SQLiteOpenHelper(context.applicationContext, name, null, schema.version) {
        override fun onConfigure(db: SQLiteDatabase) {
            if (schema.wal) db.enableWriteAheadLogging()
        }

        override fun onCreate(db: SQLiteDatabase) = schema.create(AndroidSqlDb({ db }, { db }) {})

        override fun onUpgrade(db: SQLiteDatabase, oldVersion: Int, newVersion: Int) =
            schema.upgrade(AndroidSqlDb({ db }, { db }) {}, oldVersion, newVersion)
    }
    return AndroidSqlDb({ helper.readableDatabase }, { helper.writableDatabase }, helper::close)
}

private class AndroidSqlDb(
    private val readDb: () -> SQLiteDatabase,
    private val writeDb: () -> SQLiteDatabase,
    private val onClose: () -> Unit,
) : SqlDb {
    override fun execute(sql: String, vararg args: Any?) {
        val db = writeDb()
        if (args.isEmpty()) db.execSQL(sql)
        else db.execSQL(sql, Array(args.size) { i -> args[i].let { if (it is Boolean) (if (it) 1 else 0) else it } })
    }

    override fun <T> query(sql: String, args: List<String>, map: (SqlRow) -> T): List<T> =
        readDb().rawQuery(sql, args.toTypedArray()).use { c ->
            val row = CursorRow(c)
            buildList { while (c.moveToNext()) add(map(row)) }
        }

    override fun <T> transaction(block: () -> T): T {
        val db = writeDb()
        db.beginTransaction()
        try {
            val out = block()
            db.setTransactionSuccessful()
            return out
        } finally {
            db.endTransaction()
        }
    }

    override fun close() = onClose()
}

private class CursorRow(private val c: Cursor) : SqlRow {
    private fun i(column: String) = c.getColumnIndexOrThrow(column)
    override fun isNull(column: String) = c.isNull(i(column))
    override fun string(column: String): String = c.getString(i(column))
    override fun long(column: String): Long = c.getLong(i(column))
}
