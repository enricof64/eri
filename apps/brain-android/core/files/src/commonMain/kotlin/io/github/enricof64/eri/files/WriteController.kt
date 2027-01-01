// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

import kotlinx.coroutines.CancellationException

/** What a write ended as. [Unknown] is the honest third answer: the request left and nobody can say whether it was applied. */
sealed interface WriteResult {
    /** [item] is null for a delete (nothing is left to show). */
    data class Done(val item: FileItem?) : WriteResult
    data class Failed(val error: FilesError) : WriteResult
    /** Lost answer and no stored result either (or one older than the retention): a person decides, never "assume it failed". [op] is kept for a later lookup. */
    data class Unknown(val op: FileOp) : WriteResult
}

/**
 * The writes of the browser (new folder, rename, move, delete, restore) as logic: every operation is built from what the person
 * SAW (the item with its revisions, the folder's `dirRev`), so a change made meanwhile by someone else is a 412/409 and not a
 * silent overwrite. Rename is a move inside the same folder. Names and cycles are checked before the request; the server stays the
 * authority.
 *
 * A lost answer is never read as a failure: [settle] asks `GET /ops/{id}` first and resends the SAME operation (same id, same
 * fields: see [OpsWire]) only when the server says it never saw it. Folder paths come from the breadcrumb the screen carries
 * (a tree item has no path). Paths are those of a person with the whole space; a person with one granted folder is S5.
 */
class WriteController(
    private val backend: FilesBackend,
    private val space: String,
    private val newOpId: () -> String,
    private val nowSec: () -> Long,
    private val names: NameNormalizer = NoNormalizer,
) {
    /** [siblings]: the names already in [parentPath] (the listed page), to refuse `A.txt` next to `a.txt` before the server does. */
    suspend fun mkdir(parentPath: String, name: String, siblings: Collection<String> = emptyList()): WriteResult {
        nameProblem(name, siblings)?.let { return it }
        return send(FileOp.Mkdir(newOpId(), FilePath.child(parentPath, name)))
    }

    suspend fun rename(item: FileItem, parentPath: String, newName: String, siblings: Collection<String> = emptyList()): WriteResult {
        if (newName == item.name) return WriteResult.Done(item)
        nameProblem(newName, siblings.filter { it != item.name })?.let { return it }
        return send(moveOp(item, FilePath.child(parentPath, item.name), FilePath.child(parentPath, newName), replace = false))
    }

    /** Move [item] (at [fromPath]) into the folder [toFolder]. [replace] overwrites a file of the same name: the person said so. */
    suspend fun move(item: FileItem, fromPath: String, toFolder: String, siblings: Collection<String> = emptyList(), replace: Boolean = false): WriteResult {
        if (item.isDir && FilePath.isInside(toFolder, fromPath)) return WriteResult.Failed(FilesError.Cycle("a folder cannot go into itself"))
        if (FilePath.parent(fromPath) == FilePath.split(toFolder).joinToString("/")) return WriteResult.Done(item)
        if (!replace) nameProblem(item.name, siblings)?.let { return it }
        return send(moveOp(item, fromPath, FilePath.child(toFolder, item.name), replace))
    }

    /** To the trash. A folder carries the `dirRev` it was listed with (the server answers 428 without it, 412 when it changed since). */
    suspend fun delete(item: FileItem, path: String): WriteResult = send(
        FileOp.Delete(newOpId(), path, baseContentRev = item.contentRev, basePlaceRev = item.placeRev, baseDirRev = if (item.isDir) item.dirRev else null, expectedItem = item.id),
    )

    suspend fun restoreFromTrash(entry: TrashEntry): WriteResult = send(FileOp.RestoreTrash(newOpId(), entry.id))

    suspend fun restoreVersion(version: FileVersion): WriteResult = try {
        WriteResult.Done(backend.restoreVersion(space, version.id))
    } catch (e: CancellationException) { throw e } catch (e: FilesError) { WriteResult.Failed(e) }

    /** Send one operation; a lost answer goes through [settle]. Public so a screen can offer "check again" on an [WriteResult.Unknown]. */
    suspend fun send(op: FileOp): WriteResult {
        val sentAt = nowSec()
        val outcome = try {
            applyOnce(op).singleOrNull() ?: return WriteResult.Failed(FilesError.Decode("no answer for the operation"))
        } catch (e: CancellationException) { throw e } catch (e: FilesError) {
            return if (inDoubt(e)) settle(op, sentAt) else WriteResult.Failed(e)
        }
        return when (outcome) {
            is OpOutcome.Done -> WriteResult.Done(outcome.item)
            is OpOutcome.Failed -> WriteResult.Failed(outcome.error)
        }
    }

    /** A 401 is often a passing moment (a restart, a rotated key): the backend has dropped its session, so ONE retry mints a new one. Not applied, so safe to resend. */
    private suspend fun applyOnce(op: FileOp): List<OpOutcome> = try {
        backend.apply(space, listOf(op))
    } catch (e: FilesError.Unauthorized) {
        backend.apply(space, listOf(op))
    }

    /** The request may have been applied: ask. Applied = done; never applied = send the SAME operation again, once; anything else = unknown. */
    suspend fun settle(op: FileOp, sentAtSec: Long = nowSec()): WriteResult {
        // the server records no result for a trash restore: there is nothing to ask and sending it again could do the wrong thing. The screen refreshes the trash.
        if (op is FileOp.RestoreTrash) return WriteResult.Unknown(op)
        val status = try { backend.opStatus(space, op.opId, sentAtSec) } catch (e: CancellationException) { throw e } catch (e: FilesError) { return WriteResult.Unknown(op) }
        return when (status) {
            is OpStatus.Applied -> {
                val id = status.record.item
                if (status.record.deleted || id == null) WriteResult.Done(null)
                else try { WriteResult.Done(backend.item(space, id)) } catch (e: CancellationException) { throw e } catch (e: FilesError) { WriteResult.Done(null) }
            }
            is OpStatus.NotApplied -> try {
                when (val o = backend.apply(space, listOf(op)).singleOrNull()) {
                    is OpOutcome.Done -> WriteResult.Done(o.item)
                    is OpOutcome.Failed -> if (inDoubt(o.error)) WriteResult.Unknown(op) else WriteResult.Failed(o.error)
                    null -> WriteResult.Unknown(op)
                }
            } catch (e: CancellationException) { throw e } catch (e: FilesError) { if (inDoubt(e)) WriteResult.Unknown(op) else WriteResult.Failed(e) }
            is OpStatus.Expired -> WriteResult.Unknown(op)
        }
    }

    private fun inDoubt(e: FilesError) = e is FilesError.Unreachable || e is FilesError.Timeout || e is FilesError.Server || e is FilesError.Decode

    private fun moveOp(item: FileItem, from: String, to: String, replace: Boolean) =
        FileOp.Move(newOpId(), from, to, replace, baseContentRev = item.contentRev, basePlaceRev = item.placeRev, expectedItem = item.id)

    private fun nameProblem(name: String, siblings: Collection<String>): WriteResult.Failed? {
        if (FilesNames.problem(name) != null) return WriteResult.Failed(FilesError.InvalidName("not a valid name"))
        if (FilesNames.collisions(name, siblings, names).isNotEmpty()) return WriteResult.Failed(FilesError.NameExists("a name with the same key exists in the folder"))
        return null
    }
}
