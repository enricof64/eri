// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files.app.provider

import io.github.enricof64.eri.files.Entry
import io.github.enricof64.eri.files.FilesError
import io.github.enricof64.eri.files.FilesLoad
import io.github.enricof64.eri.files.FilesOffline
import io.github.enricof64.eri.files.FilesRepository
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.CoroutineStart
import kotlinx.coroutines.Deferred
import kotlinx.coroutines.async
import kotlinx.coroutines.withTimeoutOrNull
import java.util.concurrent.ConcurrentHashMap

/**
 * The children of a folder for the system's lists: what the phone already has comes first and the server is asked in the background,
 * the way the browse screen does. A list that answers within [fastMs] is returned fresh; a slower one returns what is known with
 * `loading = true` and a change notification follows when it is done. One fetch per folder at a time, and a folder that was just
 * fetched is "fresh" for [freshMs]: the re-query that the notification causes returns the new rows and starts nothing (no loop).
 *
 * Paths: a page read through [FilesRepository.folder] is stored in the cache the app's own screens read, with each item's path built from
 * the folder path given here. A WRONG path would put wrong paths where later writes of the app read them, so a folder whose path is not
 * known is only ever served from the cache, read-only, never fetched through the repository.
 */
internal class ProviderListing(
    private val scope: CoroutineScope,
    private val nowMs: () -> Long,
    private val notify: (profile: String, space: String, parent: String?) -> Unit,
    private val cap: Int = CAP,
    private val pageSize: Int = PAGE,
    private val freshMs: Long = FRESH_MS,
    private val fastMs: Long = FAST_MS,
) {
    class Result(
        val items: List<Entry>, val loading: Boolean, val offline: FilesOffline? = null,
        /** More than [CAP] entries exist: only the first ones are listed. */
        val truncated: Boolean = false, val error: FilesError? = null,
    )

    private class Job(val deferred: Deferred<Result>) { @Volatile var partial: Result? = null }

    private val inflight = ConcurrentHashMap<String, Job>()
    private val done = ConcurrentHashMap<String, Pair<Long, Result>>()
    private val items = object : LinkedHashMap<String, Entry>(256, 0.75f, true) {
        override fun removeEldestEntry(eldest: MutableMap.MutableEntry<String, Entry>?) = size > ITEM_CAP
    }

    private fun key(profile: String, space: String, parent: String?) = "$profile|$space|${parent.orEmpty()}"
    private fun itemKey(profile: String, space: String, id: String) = "$profile|$space|$id"

    /** An entry seen in a listing (with its path): lets `queryDocument`, `isChildDocument` and the path of a folder answer with no request. */
    fun known(profile: String, space: String, id: String): Entry? = synchronized(items) { items[itemKey(profile, space, id)] }

    fun remember(profile: String, space: String, e: Entry) { synchronized(items) { items[itemKey(profile, space, e.item.id)] = e } }

    fun forget(profile: String, space: String, id: String) { synchronized(items) { items.remove(itemKey(profile, space, id)) } }

    /** After a change of our own: the next query of this folder asks the server again. */
    fun invalidate(profile: String, space: String, parent: String?) { done.remove(key(profile, space, parent)) }

    fun clear() { done.clear(); synchronized(items) { items.clear() } }

    /** [path] is the folder's path in its space (empty for the root), or null when it is not known. */
    suspend fun children(repo: FilesRepository, profile: String, space: String, parent: String?, path: String?): Result {
        val k = key(profile, space, parent)
        done[k]?.let { (at, r) -> if (nowMs() - at < freshMs) return r }
        if (path == null) return readOnlyCached(repo, space, parent)
        val job = inflight.computeIfAbsent(k) { startJob(k, repo, profile, space, parent, path) }
        withTimeoutOrNull(fastMs) { job.deferred.await() }?.let { return it }
        if (job.deferred.isCompleted) return job.deferred.await()
        // too slow: what is known now, and a notification when the answer is in (runs at once if it arrived meanwhile)
        job.deferred.invokeOnCompletion { notify(profile, space, parent) }
        return job.partial?.takeIf { it.items.isNotEmpty() }?.let { Result(it.items, true, it.offline, it.truncated) }
            ?: cachedFirst(repo, space, parent)?.let { Result(it.items, true, it.offline) }
            ?: Result(emptyList(), true)
    }

    private fun readOnlyCached(repo: FilesRepository, space: String, parent: String?): Result =
        cachedFirst(repo, space, parent) ?: Result(emptyList(), false, error = FilesError.Unreachable("folder not known"))

    private fun cachedFirst(repo: FilesRepository, space: String, parent: String?): Result? =
        repo.cachedFolder(space, parent, "")?.let { c -> Result(c.data.entries, false, c.offline, truncated = c.data.next != null) }

    private fun startJob(k: String, repo: FilesRepository, profile: String, space: String, parent: String?, path: String): Job {
        lateinit var job: Job
        // lazy: `job` must exist before the first page can report its progress
        val d = scope.async(start = CoroutineStart.LAZY) {
            var result: Result
            try {
                result = loadAll(repo, space, parent, path) { job.partial = it }
                result.items.forEach { remember(profile, space, it) }
                // an error is not "fresh": the next query tries again
                if (result.error == null) done[k] = nowMs() to result
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                result = Result(emptyList(), false, error = FilesError.Decode("listing failed"))
            } finally {
                inflight.remove(k)
            }
            result
        }
        job = Job(d)
        d.start()
        return job
    }

    private suspend fun loadAll(repo: FilesRepository, space: String, parent: String?, path: String, progress: (Result) -> Unit): Result {
        val all = ArrayList<Entry>()
        var offline: FilesOffline? = null
        var after: String? = null
        var truncated = false
        while (true) {
            when (val r = repo.folder(space, parent, path, after, pageSize)) {
                is FilesLoad.Failed -> return Result(all, false, offline, truncated, if (all.isEmpty()) r.error else null)
                is FilesLoad.Ready -> {
                    all += r.data.entries
                    offline = offline ?: r.offline
                    after = r.data.next
                    if (after == null) break
                    if (all.size >= cap) { truncated = true; break }
                    progress(Result(all.toList(), true, offline))
                }
            }
        }
        return Result(all, false, offline, truncated)
    }

    companion object {
        const val CAP = 5000
        const val PAGE = 500
        const val FRESH_MS = 20_000L
        const val FAST_MS = 1_500L
        private const val ITEM_CAP = 20_000
    }
}
