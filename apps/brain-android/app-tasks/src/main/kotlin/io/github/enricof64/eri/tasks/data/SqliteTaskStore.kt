package io.github.enricof64.eri.tasks.data

import android.content.Context
import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.store.TasksDb
import io.github.enricof64.eri.store.TasksSchema
import io.github.enricof64.eri.store.openAndroidSqlDb
import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import kotlinx.serialization.builtins.ListSerializer
import java.io.File

/**
 * The tasks of one profile in SQLite (no library: same choice as ERI Note). Rows are
 * JSON blobs keyed by local id, cached in memory after the first read; every write goes
 * to disk before [changes] moves. The SQL and the schema are [TasksDb] in `:core:store`
 * (shared with iOS, SPEC §210); the JSON, the cache and the write lock stay here. The
 * file lives in `no_backup/` (a cache of the server + unsent edits).
 */
class SqliteTaskStore(
    context: Context,
    file: File,
    private val io: CoroutineDispatcher = Dispatchers.IO,
) : TaskStore {
    private val tasks = TasksDb(openAndroidSqlDb(context, file.also { it.parentFile?.mkdirs() }.path, TasksSchema))
    private val lock = Mutex()
    private var cache: LinkedHashMap<String, LocalTask>? = null
    private var listCache: List<LocalList>? = null
    private val _changes = MutableStateFlow(0L)
    override val changes: StateFlow<Long> = _changes.asStateFlow()

    private fun bump() { _changes.value = _changes.value + 1 }

    private fun loaded(): LinkedHashMap<String, LocalTask> = cache ?: LinkedHashMap<String, LocalTask>().also { map ->
        for (json in tasks.allJson()) {
            runCatching { BrainJson.decodeFromString(LocalTask.serializer(), json) }.getOrNull()
                ?.let { map[it.localId] = it }
        }
        cache = map
    }

    private fun write(t: LocalTask) {
        tasks.put(t.localId, BrainJson.encodeToString(LocalTask.serializer(), t))
    }

    override suspend fun all(): List<LocalTask> = withContext(io) { lock.withLock { loaded().values.toList() } }

    override suspend fun get(localId: String): LocalTask? = withContext(io) { lock.withLock { loaded()[localId] } }

    override suspend fun insert(task: LocalTask) {
        withContext(io) { lock.withLock { write(task); loaded()[task.localId] = task } }
        bump()
    }

    override suspend fun update(localId: String, change: (LocalTask) -> LocalTask?): LocalTask? {
        val out = withContext(io) {
            lock.withLock {
                val rows = loaded()
                val cur = rows[localId] ?: return@withLock null
                val next = change(cur)?.copy(localId = localId) ?: return@withLock cur
                write(next)
                rows[localId] = next
                next
            }
        }
        bump()
        return out
    }

    override suspend fun purge(localId: String) {
        withContext(io) { lock.withLock { tasks.delete(localId); loaded().remove(localId) } }
        bump()
    }

    override suspend fun lists(): List<LocalList> = withContext(io) {
        lock.withLock {
            listCache ?: (meta0(LISTS_KEY)?.let {
                runCatching { BrainJson.decodeFromString(ListSerializer(LocalList.serializer()), it) }.getOrNull()
            } ?: emptyList()).also { listCache = it }
        }
    }

    override suspend fun setLists(lists: List<LocalList>) {
        withContext(io) {
            lock.withLock {
                setMeta0(LISTS_KEY, BrainJson.encodeToString(ListSerializer(LocalList.serializer()), lists))
                listCache = lists
            }
        }
        bump()
    }

    private fun meta0(key: String): String? = tasks.meta(key)

    private fun setMeta0(key: String, value: String?) = tasks.setMeta(key, value)

    override suspend fun meta(key: String): String? = withContext(io) { lock.withLock { meta0(key) } }

    override suspend fun setMeta(key: String, value: String?) {
        withContext(io) { lock.withLock { setMeta0(key, value) } }
        bump()
    }

    fun close() = tasks.close()

    companion object {
        private const val LISTS_KEY = "lists"
    }
}
