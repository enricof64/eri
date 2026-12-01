// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.store

/**
 * The tasks database: rows are JSON blobs keyed by local id, plus a key/value table. The JSON is
 * the app's (`LocalTask`), so this class only moves strings; the store that wraps it decodes, caches
 * and serialises writes. Same SQL as the Android apps have always run (SPEC §210).
 */
class TasksDb(private val db: SqlDb) {
    /** Every task's JSON, in table order (the order the store has always loaded them). */
    fun allJson(): List<String> = db.query("SELECT json FROM tasks") { it.string("json") }

    /** Insert or replace the task [localId]. */
    fun put(localId: String, json: String) = db.execute("INSERT OR REPLACE INTO tasks (local_id, json) VALUES (?, ?)", localId, json)

    fun delete(localId: String) = db.execute("DELETE FROM tasks WHERE local_id = ?", localId)

    fun meta(key: String): String? =
        db.query("SELECT value FROM meta WHERE key = ?", listOf(key)) { it.stringOrNull("value") }.firstOrNull()

    fun setMeta(key: String, value: String?) {
        if (value == null) db.execute("DELETE FROM meta WHERE key = ?", key)
        else db.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", key, value)
    }

    fun close() = db.close()
}
