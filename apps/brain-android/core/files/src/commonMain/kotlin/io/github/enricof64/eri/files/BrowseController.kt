// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json

/** One place in the browser: a space, or a folder inside it. The first crumb of a space has `id == null` and an empty path. */
@Serializable
data class Crumb(
    val space: String, val id: String?, val path: String, val title: String,
    /** Set on every crumb under a folder that was shared with the person: they see that folder as the top, paths are relative to it. */
    val shared: SharedFolder? = null,
)

data class BrowseState(
    val crumbs: List<Crumb> = emptyList(),
    val entries: List<Entry> = emptyList(),
    val next: String? = null,
    val loading: Boolean = false,
    /** Set when the list comes from the cache because the server could not be reached. */
    val offline: FilesOffline? = null,
    /** Set while the list on screen is the cached one and the server is being asked again (its age says how old the list is). */
    val stale: FilesOffline? = null,
    /** True while a cached list is shown and the refresh runs in the background (the list stays; only a thin indicator appears). */
    val refreshing: Boolean = false,
    /** When the list on screen was last read from the server (now, after a live answer); null for a cached or offline list. */
    val updatedAtMs: Long? = null,
    val error: FilesError? = null,
    val pinned: Set<String> = emptySet(),
    /** The links of a project folder (SPEC 1012): shown above the files, never part of [entries], never pinned or synced. */
    val links: List<FolderLink> = emptyList(),
    /** May the person add or remove links here (write on the project folder). */
    val linksWritable: Boolean = false,
)

/**
 * The state holder of the browse screen (board 1): the folder stack, paging, folders first then names, the cache age, and the
 * pins of the folder. Pure: the screen collects [state] and calls [open], [back], [more], [togglePin]. The repository carries the
 * path down; this class never builds a path itself except through it.
 */
class BrowseController(
    private val repo: FilesRepository,
    private val pins: PinStore,
    private val now: () -> Long,
) {
    private val _state = MutableStateFlow(BrowseState())
    val state: StateFlow<BrowseState> = _state.asStateFlow()

    val current: Crumb? get() = _state.value.crumbs.lastOrNull()

    /** A space another screen asked to open (the Shared tab): the browse screen opens it as soon as it has the spaces. */
    var pendingSpace: String? = null

    /**
     * The names of the spaces of kind `projects` (the screen sets them from the list of spaces): only inside a folder of one of them are
     * links asked for, so every other folder costs no extra request. Empty = links are off.
     */
    var linkSpaces: Set<String> = emptySet()

    /** A folder another screen asked to open (a search result): the browse screen opens it as a place of its own. */
    var pendingFolder: Crumb? = null

    /** A shared folder another screen asked to open (the Shared tab). */
    var pendingShared: SharedFolder? = null

    /**
     * Opens a folder shared with the person as a root of its own. The space's root is never listed (a person with folder grants
     * only may not): the folder is asked for by its id, and what comes back has paths relative to it. Back from here leaves the browser.
     */
    suspend fun openShared(f: SharedFolder) = go(listOf(Crumb(f.space, f.item, "", f.name, shared = f)))

    /** Opens the real folder behind a link: Back returns to the project folder. An unavailable link does nothing. */
    suspend fun openLink(l: FolderLink) {
        val t = l.target?.takeIf { l.available } ?: return
        go(FolderLinks.crumbsFor(_state.value.crumbs, t))
    }

    /** Opens a folder as a place of its own (a favourite): the stack starts there. */
    suspend fun openTarget(t: LinkTarget) = go(listOf(Crumb(t.space, t.id, "", t.name)))

    /** Opens a folder found elsewhere (a search result) as a place of its own; Back leaves the browser. */
    suspend fun openFolder(c: Crumb) = go(listOf(c))

    /** Reopens a folder stack saved before the screen was recreated (rotation, process death); an empty stack does nothing. */
    suspend fun restore(crumbs: List<Crumb>) { if (crumbs.isNotEmpty()) go(crumbs) }

    /** Back to the list of spaces. */
    fun closeAll() { _state.value = BrowseState() }

    suspend fun openSpace(space: Space) = go(listOf(Crumb(space.name, null, "", space.name)))

    suspend fun open(folder: Entry) {
        val c = current ?: return
        if (!folder.item.isDir) return
        go(_state.value.crumbs + Crumb(c.space, folder.item.id, folder.path, folder.item.name, c.shared))
    }

    /** Back one folder; false when already at the top (the caller leaves the screen). */
    suspend fun back(): Boolean {
        val cs = _state.value.crumbs
        if (cs.size <= 1) return false
        go(cs.dropLast(1)); return true
    }

    suspend fun refresh() { current?.let { go(_state.value.crumbs) } }

    suspend fun more() {
        val s = _state.value; val c = current ?: return; val after = s.next ?: return
        if (s.loading || s.refreshing) return
        val gen = generation
        _state.value = s.copy(loading = true)
        val r = repo.folder(c.space, c.id, c.path, after)
        // the person went to another folder while this page was on its way: it belongs to the old one
        if (gen != generation) return
        when (r) {
            is FilesLoad.Failed -> _state.value = _state.value.copy(loading = false, error = r.error)
            is FilesLoad.Ready -> _state.value = _state.value.copy(
                entries = order(_state.value.entries + r.data.entries), next = r.data.next, loading = false, offline = r.offline, error = null,
                updatedAtMs = if (r.offline == null) now() else _state.value.updatedAtMs,
            )
        }
    }

    fun togglePin(e: Entry, space: String) {
        if (e.item.isDir) return
        val had = pins.all().any { it.space == space && it.itemId == e.item.id }
        if (had) pins.remove(space, e.item.id) else pins.put(Pin(space, e.item.id, e.path, e.item.etag, e.item.size, now()))
        _state.value = _state.value.copy(pinned = pinnedIds(space))
    }

    private fun pinnedIds(space: String) = pins.all().filter { it.space == space }.map { it.itemId }.toSet()

    /** Bumped by every [go]: an answer that finds a newer number is no longer wanted. */
    private var generation = 0

    private suspend fun go(crumbs: List<Crumb>) {
        val c = crumbs.last()
        val gen = ++generation
        // The last list of this folder is shown AT ONCE (when there is one) and the server is asked behind it: no blank wait on a slow
        // network. Without a cache the screen loads as it always did. Only the list is replaced when the answer comes; a same list changes nothing.
        val cached = repo.cachedFolder(c.space, c.id, c.path)
        val stay = cached != null && _state.value.crumbs == crumbs && _state.value.entries.isNotEmpty()
        if (cached != null) {
            // a refresh of the folder already shown keeps what is on screen (scroll and selection stay); another folder starts from its cache
            val shown = if (stay) _state.value.entries else order(cached.data.entries)
            _state.value = _state.value.copy(
                crumbs = crumbs, loading = false, refreshing = true, error = null, entries = shown,
                next = if (stay) _state.value.next else cached.data.next,
                offline = null, stale = cached.offline, updatedAtMs = null, pinned = pinnedIds(c.space),
                links = if (stay) _state.value.links else emptyList(), linksWritable = stay && _state.value.linksWritable,
            )
        } else {
            _state.value = _state.value.copy(
                crumbs = crumbs, loading = true, refreshing = false, error = null, entries = emptyList(), next = null, offline = null, stale = null, updatedAtMs = null,
            )
        }
        val r = repo.folder(c.space, c.id, c.path)
        // only the latest request answers: an earlier folder that arrives late must not replace the one now open
        if (gen != generation) return
        when (r) {
            // a refusal (sign-in, forbidden, gone) is never masked by the old list that was shown while asking
            is FilesLoad.Failed -> _state.value = _state.value.copy(
                loading = false, refreshing = false, offline = null, stale = null, entries = emptyList(), next = null, error = r.error,
            )
            is FilesLoad.Ready -> {
                _state.value = BrowseState(
                    crumbs = crumbs, entries = order(r.data.entries), next = r.data.next, offline = r.offline, pinned = pinnedIds(c.space),
                    updatedAtMs = if (r.offline == null) now() else null, links = if (stay) _state.value.links else emptyList(), linksWritable = stay && _state.value.linksWritable,
                )
                loadLinks(crumbs, c)
            }
        }
    }

    /** The links of the folder just shown, when it is a project folder; the files are already on screen, so a slow answer delays nothing. */
    private suspend fun loadLinks(crumbs: List<Crumb>, c: Crumb) {
        val id = c.id ?: return
        if (c.space !in linkSpaces) return
        val r = repo.links(c.space, id) ?: return
        // the person may have gone elsewhere while this was asked
        if (_state.value.crumbs != crumbs) return
        _state.value = _state.value.copy(links = r.links, linksWritable = r.writable)
    }

    /** Add a link to [target] in the folder shown, then reload it. The server decides everything (loops, duplicates, permission). */
    suspend fun addLink(target: Destination, allowShared: Boolean = false): FilesError? {
        val c = current ?: return null
        val id = c.id ?: return null
        val tid = target.id ?: return FilesError.BadRequest("not_a_folder", "name a folder, not a whole space")
        return try { repo.addLink(c.space, id, target.space, tid, target.title, allowShared); refresh(); null }
        catch (e: kotlinx.coroutines.CancellationException) { throw e } catch (e: FilesError) { e }
    }

    suspend fun removeLink(l: FolderLink): FilesError? {
        val c = current ?: return null
        val id = c.id ?: return null
        return try { repo.removeLink(c.space, id, l.id); refresh(); null }
        catch (e: kotlinx.coroutines.CancellationException) { throw e } catch (e: FilesError) { e }
    }

    /** Folders first, then by name without regard to case: a stable order the person can predict. */
    private fun order(l: List<Entry>): List<Entry> =
        l.sortedWith(compareBy<Entry>({ !it.item.isDir }, { it.item.name.lowercase() }))
}

/** What a pin needs now: the pins whose item changed or moved on the server, so the app can download the new copy. */
object PinSweep {
    fun stale(pins: List<Pin>, current: Map<String, Entry?>): List<Pin> =
        pins.filter { Pins.status(it, current[it.space + "/" + it.itemId]) != PinStatus.UP_TO_DATE }

    /**
     * The pinned files among [listed] (a folder of [space] as the server lists it now), as they are now: each must hold a local copy of
     * THIS revision. One that is new (the file changed), or whose first download failed, is fetched again; the host answers at once when
     * the copy is already there. Folders and unpinned files are left out.
     */
    fun due(pins: List<Pin>, space: String, listed: List<Entry>): List<Pair<Pin, Entry>> {
        val mine = pins.filter { it.space == space }.associateBy { it.itemId }
        return listed.filter { !it.item.isDir }.mapNotNull { e -> mine[e.item.id]?.let { it to e } }
    }
}

/**
 * The folder stack as text, so that it survives a rotation and the death of the process (saved instance state holds strings).
 * The text carries a [key] naming who it belongs to (profile or demo): a stack saved for another key is not restored.
 */
object BrowseNav {
    @Serializable private class Saved(val key: String, val crumbs: List<Crumb>)

    private val json = Json { ignoreUnknownKeys = true }

    fun encode(key: String, crumbs: List<Crumb>): String =
        if (crumbs.isEmpty()) "" else json.encodeToString(Saved.serializer(), Saved(key, crumbs))

    /** The saved stack, or empty when there is none, it is for another [key], or it cannot be read (a damaged state never blocks the app). */
    fun decode(key: String, text: String): List<Crumb> {
        if (text.isEmpty()) return emptyList()
        val s = runCatching { json.decodeFromString(Saved.serializer(), text) }.getOrNull() ?: return emptyList()
        return if (s.key == key) s.crumbs else emptyList()
    }
}
