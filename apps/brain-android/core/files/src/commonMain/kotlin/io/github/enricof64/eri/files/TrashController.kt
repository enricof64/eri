// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

import kotlinx.coroutines.CancellationException

/**
 * The trash of one space as logic for a screen: the list (newest first), restore, delete for good, empty. Restore goes through
 * [WriteController] (so a lost answer is settled by asking, never guessed); deleting for good is a different call that exists only
 * where the backend has TRASH_PURGE. The confirmation is the screen's, this class never asks and never deletes on its own.
 */
class TrashController(
    private val backend: FilesBackend,
    private val space: String,
    private val writer: WriteController,
) {
    sealed interface Listing {
        data class Ready(val entries: List<TrashEntry>) : Listing
        data class Failed(val error: FilesError) : Listing
    }

    suspend fun list(): Listing = try {
        Listing.Ready(backend.trash(space).sortedWith(compareByDescending<TrashEntry> { it.ts }.thenByDescending { it.id }))
    } catch (e: CancellationException) { throw e } catch (e: FilesError) { Listing.Failed(e) }

    /** Back to where it was. A name taken meanwhile is the server's `name_exists`: shown as it is, the person renames and tries again. */
    suspend fun restore(entry: TrashEntry): WriteResult = writer.restoreFromTrash(entry)

    /**
     * "Undo" right after moving [path] to the trash: the newest trash entry of that path is put back. The delete answer carries no
     * trash id, so the entry is looked up by its former path; nothing found means it is already gone (or restored), never a guess.
     */
    suspend fun undoDelete(path: String): WriteResult {
        val entry = try {
            backend.trash(space).filter { it.path == path }.maxWithOrNull(compareBy<TrashEntry> { it.ts }.thenBy { it.id })
        } catch (e: CancellationException) { throw e } catch (e: FilesError) { return WriteResult.Failed(e) }
        return if (entry == null) WriteResult.Failed(FilesError.NotFound("not in the trash")) else restore(entry)
    }

    suspend fun purge(entry: TrashEntry): WriteResult = purgeCall { backend.purgeTrash(space, entry.id) }

    /** Every entry, for good. */
    suspend fun empty(): WriteResult = purgeCall { backend.purgeTrash(space, null) }

    private suspend fun purgeCall(f: suspend () -> Unit): WriteResult = try {
        f(); WriteResult.Done(null)
    } catch (e: CancellationException) { throw e } catch (e: FilesError) { WriteResult.Failed(e) }

    companion object {
        /** The name to show for an entry: its former path's last part (the path says where it will return). */
        fun title(e: TrashEntry): String = FilePath.name(e.path).ifEmpty { e.path }
        fun place(e: TrashEntry): String = FilePath.parent(e.path)
    }
}
