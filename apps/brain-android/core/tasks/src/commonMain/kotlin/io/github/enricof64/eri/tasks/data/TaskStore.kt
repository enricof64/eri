// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.tasks.data

import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock

/**
 * The phone's tasks and lists, one store per profile. Every write bumps
 * [changes], which the UI, the reminders and the widget observe. [update] is
 * atomic (read-modify-write under the store's lock): the UI and the sync
 * engine can both write the same task without losing either change.
 *
 * A person has hundreds of tasks, not millions: queries are done in memory
 * on [all]; the SQLite store keeps rows on disk as JSON.
 */
interface TaskStore {
    val changes: StateFlow<Long>

    /** Every task, tombstones included. */
    suspend fun all(): List<LocalTask>
    suspend fun get(localId: String): LocalTask?
    suspend fun insert(task: LocalTask)

    /** Applies [change] to the current row; null from [change] leaves it. Returns the new row. */
    suspend fun update(localId: String, change: (LocalTask) -> LocalTask?): LocalTask?
    suspend fun purge(localId: String)

    suspend fun lists(): List<LocalList>
    suspend fun setLists(lists: List<LocalList>)

    suspend fun meta(key: String): String?
    suspend fun setMeta(key: String, value: String?)
}

suspend fun TaskStore.visible(): List<LocalTask> = all().filter { !it.deleted }
suspend fun TaskStore.dirty(): List<LocalTask> = all().filter { it.dirty }.sortedBy { it.modified }

/** For tests and previews: the same semantics as the SQLite store. */
class InMemoryTaskStore : TaskStore {
    private val lock = Mutex()
    private val rows = LinkedHashMap<String, LocalTask>()
    private var listRows: List<LocalList> = emptyList()
    private val metas = HashMap<String, String>()
    private val _changes = MutableStateFlow(0L)
    override val changes: StateFlow<Long> = _changes.asStateFlow()

    private fun bump() { _changes.value = _changes.value + 1 }

    override suspend fun all() = lock.withLock { rows.values.toList() }
    override suspend fun get(localId: String) = lock.withLock { rows[localId] }

    override suspend fun insert(task: LocalTask) {
        lock.withLock { rows[task.localId] = task }
        bump()
    }

    override suspend fun update(localId: String, change: (LocalTask) -> LocalTask?): LocalTask? {
        val out = lock.withLock {
            val cur = rows[localId] ?: return@withLock null
            val next = change(cur) ?: return@withLock cur
            rows[localId] = next.copy(localId = localId)
            rows[localId]
        }
        bump()
        return out
    }

    override suspend fun purge(localId: String) {
        lock.withLock { rows.remove(localId) }
        bump()
    }

    override suspend fun lists() = lock.withLock { listRows }
    override suspend fun setLists(lists: List<LocalList>) {
        lock.withLock { listRows = lists }
        bump()
    }

    override suspend fun meta(key: String) = lock.withLock { metas[key] }
    override suspend fun setMeta(key: String, value: String?) {
        lock.withLock { if (value == null) metas.remove(key) else metas[key] = value }
        bump()
    }
}
