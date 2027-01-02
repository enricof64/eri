// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

import kotlinx.coroutines.CancellationException
import kotlinx.serialization.builtins.ListSerializer
import kotlinx.serialization.Serializable

/** The last good answer of one read, as JSON. Platforms plug their own store (encrypted preferences, SQLite); this module has none. */
data class CachedEntry(val json: String, val savedAtMs: Long)

/** Keyed by owner (the profile): one person's entry is never read for another's. */
interface FilesCache {
    fun get(key: String): CachedEntry?
    fun put(key: String, entry: CachedEntry)
    fun remove(key: String)
    fun clear()
    /** Every entry whose key starts with [prefix] (the offline search reads the cached folders this way). Default: none. */
    fun scan(prefix: String): List<Pair<String, CachedEntry>> = emptyList()
}

class MemoryFilesCache : FilesCache {
    private val map = HashMap<String, CachedEntry>()
    override fun get(key: String) = map[key]
    override fun scan(prefix: String) = map.entries.filter { it.key.startsWith(prefix) }.map { it.key to it.value }
    override fun put(key: String, entry: CachedEntry) { map[key] = entry }
    override fun remove(key: String) { map.remove(key) }
    override fun clear() = map.clear()
}

/** The data come from the cache because the backend could not be reached. */
data class FilesOffline(val savedAtMs: Long, val ageMs: Long)

sealed interface FilesLoad<out T> {
    data class Ready<T>(val data: T, val offline: FilesOffline? = null) : FilesLoad<T>
    data class Failed(val error: FilesError) : FilesLoad<Nothing>
}

/** An item with the path it was found at: a tree page does not carry paths, so the browser carries the folder down. */
data class Entry(val item: FileItem, val path: String)

data class Folder(val space: String, val parentId: String?, val path: String, val entries: List<Entry>, val etag: String, val next: String?)

/**
 * Reads through a [FilesBackend] and keeps the last good answer per screen. A transient failure (no network, timeout, busy, a
 * 5xx) serves the cache with its age; anything else (sign-in, forbidden, not found) is shown as it is, never masked by old data.
 * [backendId] is part of every key: two backends (or two servers) never share an entry.
 */
class FilesRepository(
    private val backend: FilesBackend,
    private val owner: String,
    private val cache: FilesCache,
    private val backendId: String = "native",
    private val now: () -> Long,
) {
    private fun key(vararg p: String) = (listOf(owner, backendId) + p).joinToString("|")

    suspend fun spaces(): FilesLoad<List<Space>> =
        read(key("spaces"), ListSerializer(Space.serializer())) { backend.spaces() }

    /** One page of a folder. [path] is the folder's own path (empty for the space root); [after] is the previous page's `next`. */
    suspend fun folder(space: String, parentId: String?, path: String, after: String? = null, limit: Int = 500): FilesLoad<Folder> {
        val k = key("folder", space, parentId.orEmpty(), after.orEmpty())
        // The cached page carries each item's path and space, so the offline search can name a place without the folder stack.
        val fetch: suspend () -> FolderPage = {
            val page = backend.listFolder(space, parentId, after, limit)
            page.copy(items = page.items.map { it.copy(path = FilePath.child(path, it.name), space = space) })
        }
        return when (val r = read(k, FolderPage.serializer(), fetch)) {
            is FilesLoad.Failed -> r
            is FilesLoad.Ready -> FilesLoad.Ready(
                Folder(space, parentId, path, r.data.items.map { Entry(it, it.path ?: FilePath.child(path, it.name)) }, r.data.etag, r.data.next),
                r.offline,
            )
        }
    }

    /**
     * The first page of a folder exactly as it was last read, with NO network call, or null when this folder was never read. The browser
     * shows it at once while [folder] asks the server again. The age is in [FilesOffline.ageMs]; it says "when", not "because offline".
     */
    fun cachedFolder(space: String, parentId: String?, path: String): FilesLoad.Ready<Folder>? {
        val c = cache.get(key("folder", space, parentId.orEmpty(), "")) ?: return null
        val page = runCatching { FilesJson.decodeFromString(FolderPage.serializer(), c.json) }.getOrNull() ?: return null
        val folder = Folder(space, parentId, path, page.items.map { Entry(it, it.path ?: FilePath.child(path, it.name)) }, page.etag, page.next)
        return FilesLoad.Ready(folder, FilesOffline(c.savedAtMs, (now() - c.savedAtMs).coerceAtLeast(0)))
    }

    /** Filename search. Results carry their own `path`; a search is never served from the cache of another query. */
    suspend fun search(query: String, space: String? = null, limit: Int = 50): FilesLoad<List<Entry>> {
        val q = query.trim()
        if (q.isEmpty()) return FilesLoad.Ready(emptyList())
        val k = key("search", space.orEmpty(), q.lowercase(), limit.toString())
        // a search is never kept: one entry per typed text would pile up for ever, and the offline search uses the folder lists instead
        return when (val r = read(k, ListSerializer(FileItem.serializer()), { backend.searchNames(q, space, limit) }, keep = false)) {
            is FilesLoad.Failed -> r
            is FilesLoad.Ready -> FilesLoad.Ready(r.data.map { Entry(it, it.path ?: it.name) }, r.offline)
        }
    }

    /** The folders shared with the caller, by name. Served from the cache like every list when the server cannot be reached. */
    suspend fun shared(): FilesLoad<List<SharedFolder>> =
        when (val r = read(key("shared"), ListSerializer(SharedFolder.serializer())) { backend.sharedWithMe() }) {
            is FilesLoad.Failed -> r
            is FilesLoad.Ready -> FilesLoad.Ready(SharedFolders.order(r.data), r.offline)
        }

    /**
     * The links of a project folder (SPEC 1012), resolved for the person. NOT served from the cache when the server cannot be reached: a link
     * list is the live one, and an old answer could name a target the person has lost since. A failure is simply "no links".
     */
    suspend fun links(space: String, folderId: String): LinksResponse? = try {
        val r = fetchOnce { backend.folderLinks(space, folderId) }
        r.copy(links = FolderLinks.order(r.links))
    } catch (e: CancellationException) { throw e } catch (e: FilesError) { null }

    suspend fun addLink(space: String, folderId: String, targetSpace: String, target: String, label: String?, allowShared: Boolean) {
        backend.addFolderLink(space, folderId, targetSpace, target, label, allowShared)
    }

    suspend fun removeLink(space: String, folderId: String, linkId: Long) = backend.removeFolderLink(space, folderId, linkId)

    suspend fun addFavourite(space: String, folderId: String, label: String? = null) { backend.addFavourite(space, folderId, label) }
    suspend fun removeFavourite(id: Long) = backend.removeFavourite(id)

    /** The person's favourites, live (same reason as [links]); null when they cannot be read. */
    suspend fun favourites(): List<FavouriteFolder>? = try {
        fetchOnce { backend.favourites() }.let { l -> l.filter { it.available } + l.filter { !it.available } }
    } catch (e: CancellationException) { throw e } catch (e: FilesError) { null }

    /**
     * What this phone already knows of the tree: every item of every folder page read before (and kept in the cache), for the
     * offline search. Built once per screen, not per keystroke. Items with no known path (an entry cached by an older build) are skipped.
     */
    fun localIndex(): LocalSearchIndex {
        val seen = HashSet<String>()
        val entries = ArrayList<Entry>()
        val prefix = key("folder") + "|"
        for ((k, c) in cache.scan(prefix)) {
            if (!k.startsWith(prefix)) continue // a store may match without regard to case: the owner is never another person's
            val page = runCatching { FilesJson.decodeFromString(FolderPage.serializer(), c.json) }.getOrNull() ?: continue
            for (it in page.items) {
                val p = it.path ?: continue
                if (seen.add((it.space ?: "") + "/" + it.id)) entries.add(Entry(it, p))
            }
        }
        return LocalSearchIndex(entries)
    }

    fun forget() = cache.clear()

    /**
     * The last cached list of spaces, with no network call: the root screen shows it at once while [spaces] refreshes, so there is no
     * blank screen when the app opens. Null when nothing is cached (a first run, or after [forget]).
     */
    fun cachedSpaces(): List<Space>? =
        cache.get(key("spaces"))?.let { c -> runCatching { FilesJson.decodeFromString(ListSerializer(Space.serializer()), c.json) }.getOrNull() }

    /**
     * One read. A 401 is often a transient (the server restarted, a signing key rotated, the session aged out while the app was idle):
     * the backend has already dropped its session by then, so ONE silent retry mints a new one. Only a 401 that survives the retry is
     * a sign-in problem for the person; network and 5xx errors are never turned into one (they fall back to the cache or say "cannot reach").
     */
    private suspend fun <T> fetchOnce(fetch: suspend () -> T): T = try {
        fetch()
    } catch (e: FilesError.Unauthorized) {
        fetch()
    }

    private suspend fun <T> read(k: String, ser: kotlinx.serialization.KSerializer<T>, fetch: suspend () -> T): FilesLoad<T> = read(k, ser, fetch, keep = true)

    private suspend fun <T> read(k: String, ser: kotlinx.serialization.KSerializer<T>, fetch: suspend () -> T, keep: Boolean): FilesLoad<T> {
        return try {
            val v = fetchOnce(fetch)
            // best effort: a full disk or a damaged cache must not turn a good answer into a crash
            if (keep) try { cache.put(k, CachedEntry(FilesJson.encodeToString(ser, v), now())) } catch (e: CancellationException) { throw e } catch (e: Exception) { }
            FilesLoad.Ready(v)
        } catch (e: CancellationException) {
            throw e
        } catch (e: FilesError) {
            fromCache(k, ser, e) ?: FilesLoad.Failed(e)
        }
    }

    private fun <T> fromCache(k: String, ser: kotlinx.serialization.KSerializer<T>, e: FilesError): FilesLoad<T>? {
        if (e.retry != Retry.LATER || e is FilesError.NoSpace || e is FilesError.Locked) return null
        val c = cache.get(k) ?: return null
        val v = runCatching { FilesJson.decodeFromString(ser, c.json) }.getOrNull() ?: return null
        return FilesLoad.Ready(v, FilesOffline(c.savedAtMs, (now() - c.savedAtMs).coerceAtLeast(0)))
    }
}

/** A file kept on the phone. Pure bookkeeping: the bytes live where the platform put them. */
@Serializable
data class Pin(val space: String, val itemId: String, val path: String, val etag: String, val size: Long, val pinnedAtMs: Long)

enum class PinStatus { UP_TO_DATE, STALE, GONE, MOVED }

interface PinStore {
    fun all(): List<Pin>
    fun put(pin: Pin)
    fun remove(space: String, itemId: String)
}

class MemoryPinStore : PinStore {
    private val m = LinkedHashMap<String, Pin>()
    override fun all() = m.values.toList()
    override fun put(pin: Pin) { m[pin.space + "/" + pin.itemId] = pin }
    override fun remove(space: String, itemId: String) { m.remove("$space/$itemId") }
}

object Pins {
    /** Compare a pin with what the server says now ([current] null = the item is gone). The etag is the content revision. */
    fun status(pin: Pin, current: Entry?): PinStatus = when {
        current == null -> PinStatus.GONE
        current.item.etag != pin.etag -> PinStatus.STALE
        current.path != pin.path -> PinStatus.MOVED
        else -> PinStatus.UP_TO_DATE
    }
}
