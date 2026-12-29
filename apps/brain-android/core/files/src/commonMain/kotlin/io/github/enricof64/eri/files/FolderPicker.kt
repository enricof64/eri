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
    repo: FilesRepository,
    private val spaces: List<Space>,
    private val lockedSpace: String? = null,
    private val disabled: (space: String, path: String) -> Boolean = { _, _ -> false },
    now: () -> Long = { 0L },
    /**
     * The picker of a LINK (SPEC 1012): it offers every space the person can read (not only where they write), but never a Projects space
     * (a link into a project folder is not a thing) nor a space seen only through shared folders. The folder chosen is only read.
     */
    private val forLink: Boolean = false,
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
}
