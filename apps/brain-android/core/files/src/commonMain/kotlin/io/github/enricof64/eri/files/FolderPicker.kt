// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

import kotlinx.coroutines.flow.StateFlow

/** A place chosen to put something in: [id] null is the root of [space]. */
data class Destination(val space: String, val id: String?, val path: String, val title: String)

/**
 * The folder picker: ONE logic for "move to..." and for the destination of a file sent from another app. It walks the same tree as
 * the browser (it IS a [BrowseController] with its own state and no pins) and adds what a destination needs:
 *  - only folders are offered ([folders]); [names] are ALL the names of the folder shown, so the move can refuse a name that is
 *    taken before any request (the server stays the authority);
 *  - [disabled] says which folders cannot be chosen (the moved folder and everything below it: never into itself);
 *  - the spaces offered are those where the person may write ([writable]); [lockedSpace] keeps a move inside the space it is in
 *    (a move across spaces is not an operation of the server).
 */
class FolderPicker(
    private val repo: FilesRepository,
    private val spaces: List<Space>,
    private val lockedSpace: String? = null,
    private val disabled: (space: String, path: String) -> Boolean = { _, _ -> false },
    now: () -> Long = { 0L },
    /**
     * The picker of a LINK (SPEC 1012): it offers every space the person can read (not only where they write), but never a Projects space
     * (a link into a project folder is not a thing) nor a space seen only through shared folders. The folder chosen is only read.
     */
    private val forLink: Boolean = false,
    /**
     * Makes a [WriteController] for a space: gives the picker "new folder here" (the Send-to screen). Null = the picker cannot create
     * folders (a move, a link). The same controller as the browser's, so the same name rules and the same lost-answer handling apply.
     */
    private val writerFor: ((space: String) -> WriteController)? = null,
    private val nowMs: () -> Long = now,
) {
    private val browse = BrowseController(repo, MemoryPinStore(), now)
    val state: StateFlow<BrowseState> = browse.state

    /** The spaces to choose from: where the person can write, or the one the move is locked to. Empty list = nothing to choose. */
    val writable: List<Space> get() =
        if (forLink) spaces.filter { it.root != null && it.kind != FolderLinks.PROJECTS_KIND }
        else spaces.filter { s -> (lockedSpace == null && FilesGate.roleOf(s) >= SpaceRole.WRITE) || s.name == lockedSpace }

    /** Starts: a locked space opens at once, a single writable space too; otherwise the screen shows [writable]. */
    suspend fun start() {
        val one = writable.singleOrNull()
        if (one != null) browse.openSpace(one) else browse.closeAll()
    }

    suspend fun openSpace(s: Space) { if (s in writable) browse.openSpace(s) }
    suspend fun open(e: Entry) { if (e.item.isDir && !isDisabled(e)) browse.open(e) }

    /** Up one level; false at the top (the screen then shows the spaces, or closes when there is one only). */
    suspend fun up(): Boolean = if (browse.back()) true else if (writable.size > 1) { browse.closeAll(); true } else false

    suspend fun refresh() = browse.refresh()

    /** Folders of the place shown, in the browser's order. */
    val folders: List<Entry> get() = browse.state.value.entries.filter { it.item.isDir }
    val names: List<String> get() = browse.state.value.entries.map { it.item.name }

    fun isDisabled(e: Entry): Boolean = e.item.isDir && disabled(browse.current?.space.orEmpty(), e.path)

    /** Where "choose here" would put things, or null while the list of spaces is shown. */
    val destination: Destination? get() = browse.current?.let { Destination(it.space, it.id, it.path, it.title) }

    /** Choosing the current place is refused when it is itself disabled (a folder moved into itself, or below itself). */
    val canChooseHere: Boolean get() = destination?.let { !disabled(it.space, it.path) } ?: false

    // ------------------------------------------------------------------ new folder here

    /** A new folder may be made at the place shown: the person can write in its space, the picker was given a writer, and the place itself is allowed. */
    val canCreateHere: Boolean get() {
        val d = destination ?: return false
        if (writerFor == null || !canChooseHere) return false
        return spaces.firstOrNull { it.name == d.space }?.let { FilesGate.roleOf(it) >= SpaceRole.WRITE } ?: false
    }

    /** What making a folder ended as. */
    sealed interface Create {
        /** Made, and now the place shown: the next "choose here" puts things in it. */
        data class Created(val destination: Destination) : Create
        data class Failed(val error: FilesError) : Create
        /** The answer was lost: nothing is known yet. [op] is asked about (and, only if the server never saw it, sent again) by [settleCreate]: no second folder. */
        data class Waiting(val op: FileOp, val name: String, val at: Destination) : Create
        /** It was made after the person had moved on: nothing opens, the place shown stays. */
        data class MadeElsewhere(val name: String) : Create
    }

    /** Makes folder [name] inside the place shown and, when it exists, opens it as the destination. Names are checked against what is listed here first. */
    suspend fun createFolder(name: String): Create {
        val d = destination ?: return Create.Failed(FilesError.BadRequest("no_place", "no place chosen"))
        if (!canCreateHere) return Create.Failed(FilesError.Forbidden())
        val w = writerFor!!(d.space)
        return finishCreate(w.mkdir(d.path, name.trim(), names), d, name.trim(), d)
    }

    /** Asks again about a [Create.Waiting]: the same operation, so the folder is made once at most. */
    suspend fun settleCreate(w: Create.Waiting): Create {
        return finishCreate(writerFor!!(w.at.space).settle(w.op, nowMs() / 1000), w.at, w.name, destination)
    }

    private suspend fun finishCreate(r: WriteResult, at: Destination, name: String, shown: Destination?): Create = when (r) {
        is WriteResult.Failed -> Create.Failed(r.error)
        is WriteResult.Unknown -> Create.Waiting(r.op, name, at)
        is WriteResult.Done -> if (shown == null || shown.space != at.space || shown.path != at.path) Create.MadeElsewhere(name) else {
            browse.refresh()
            val made = browse.state.value.entries.firstOrNull { it.item.isDir && it.item.name == name }
                ?: r.item?.let { Entry(it, FilePath.child(at.path, it.name)) }
            if (made != null) browse.open(made)
            destination?.let { Create.Created(it) } ?: Create.Failed(FilesError.NotFound())
        }
    }

    // ------------------------------------------------------------------ search

    /** What a search for a place found. [offline] = answered from the folders this phone already knows. */
    sealed interface Found {
        data class Folders(val entries: List<Entry>, val offline: Boolean) : Found
        data class Failed(val error: FilesError) : Found
    }

    private val localIndex by lazy { repo.localIndex() }

    /**
     * Folders by name, only those where a file may be added (a space of [writable], a place that is not [disabled]). The server answers
     * first; when it cannot be reached the folders already cached answer instead, so the search still works offline.
     */
    suspend fun searchFolders(query: String, limit: Int = 30): Found {
        if (query.isBlank()) return Found.Folders(emptyList(), false)
        val ok = writable.map { it.name }.toSet()
        fun usable(e: Entry): Boolean {
            val sp = e.item.space ?: ok.singleOrNull() ?: return false
            return e.item.isDir && sp in ok && !disabled(sp, e.path)
        }
        return when (val r = repo.search(query, limit = limit * 3)) {
            is FilesLoad.Ready -> Found.Folders(r.data.filter(::usable).take(limit), r.offline != null)
            is FilesLoad.Failed ->
                if (r.error.retry == Retry.LATER) Found.Folders(localIndex.search(query, limit = limit * 3).filter(::usable).take(limit), true)
                else Found.Failed(r.error)
        }
    }

    /** Opens a folder found by [searchFolders] as the place shown (its own space, its own path): "choose here" then picks it. */
    suspend fun goTo(e: Entry) {
        val sp = e.item.space ?: writable.singleOrNull()?.name ?: return
        if (!e.item.isDir || sp !in writable.map { it.name } || disabled(sp, e.path)) return
        browse.openFolder(Crumb(sp, e.item.id, e.path, e.item.name))
    }
}
