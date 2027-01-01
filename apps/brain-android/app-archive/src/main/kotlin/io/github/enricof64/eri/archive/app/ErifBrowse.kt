// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.archive.app

import io.github.enricof64.eri.files.Entry
import io.github.enricof64.eri.files.FileItem
import io.github.enricof64.eri.files.FilesBackend
import io.github.enricof64.eri.files.FilesError
import io.github.enricof64.eri.files.Retry
import io.github.enricof64.eri.files.Space
import io.github.enricof64.eri.files.SpaceChoice
import io.github.enricof64.eri.files.SpaceChoices
import io.github.enricof64.eri.files.SpaceGroup
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.ensureActive
import java.io.OutputStream

/**
 * The pure rules of the ERI Files place (spec 1000, slice A2): the rows, the sort, the sentence for a problem, the age of a saved list
 * and the chunked download. The network is the Files client of `:core:files` (`BrowseController`, `FilesRepository`); nothing is repeated here.
 */
object ErifRules {
    /**
     * The same arrangement as the phone's folders (folders first, natural names, hidden files off by default), over what the server lists.
     * An entry whose name starts with a dot counts as hidden, like on the phone.
     */
    fun arrange(entries: List<Entry>, sort: SortBy, showHidden: Boolean): List<Entry> {
        val byPath = LinkedHashMap<String, Entry>()
        val rows = entries.map { e ->
            byPath[e.item.id] = e
            ArchiveEntry(e.item.name, e.item.id, e.item.isDir, e.item.size, e.item.mtime * 1000, e.item.name.startsWith("."))
        }
        return BrowseRules.arrange(rows, sort, showHidden).mapNotNull { byPath[it.path] }
    }

    /** The spaces the person can open at the top: folder-only spaces come in through "Shared with me", never as a space of their own. */
    fun spaceRows(spaces: List<Space>): List<SpaceChoice> = SpaceChoices.build(spaces.filterNot { it.folderOnly }, last = null, inbox = false)

    fun groupsInOrder(rows: List<SpaceChoice>): List<Pair<SpaceGroup, List<SpaceChoice>>> =
        listOf(SpaceGroup.MINE, SpaceGroup.FAMILY, SpaceGroup.PROJECTS).mapNotNull { g -> rows.filter { it.group == g }.takeIf { it.isNotEmpty() }?.let { g to it } }

    /** What the person is told, in a few kinds (a screen turns each into one short sentence). */
    enum class Problem { SIGN_IN, DENIED, NOT_FOUND, NO_CONNECTION, BUSY, TOO_LARGE, OTHER }

    fun problem(e: FilesError): Problem = when (e) {
        is FilesError.Unauthorized -> Problem.SIGN_IN
        is FilesError.Forbidden, is FilesError.CapabilityMissing -> Problem.DENIED
        is FilesError.NotFound, is FilesError.ParentMissing -> Problem.NOT_FOUND
        is FilesError.TooLarge -> Problem.TOO_LARGE
        is FilesError.Unreachable, is FilesError.Timeout -> Problem.NO_CONNECTION
        is FilesError.Busy, is FilesError.Server, is FilesError.NoSpace, is FilesError.Locked -> Problem.BUSY
        else -> if (e.retry == Retry.LATER) Problem.BUSY else Problem.OTHER
    }

    enum class AgeUnit { MINUTES, HOURS, DAYS }

    /** How old a saved list is, in the coarsest unit that is not zero ("5 minutes", "3 hours", "2 days"); under a minute counts as one minute. */
    fun age(ageMs: Long): Pair<AgeUnit, Int> {
        val min = (ageMs / 60_000).coerceAtLeast(1)
        return when {
            min < 60 -> AgeUnit.MINUTES to min.toInt()
            min < 60 * 24 -> AgeUnit.HOURS to (min / 60).toInt()
            else -> AgeUnit.DAYS to (min / (60 * 24)).toInt()
        }
    }

    /** A name for the copy in the app's cache: no slashes or odd characters, the id keeps two files with the same name apart. */
    fun cacheName(item: FileItem): String {
        val safe = item.name.replace(Regex("[^A-Za-z0-9._ -]"), "_").take(80).ifBlank { "file" }
        return item.id.filter { it.isLetterOrDigit() }.take(12) + "-" + safe
    }

    const val CHUNK = 4L * 1024 * 1024

    /**
     * Reads [item] into [out] in chunks, reporting 0..1 after each. Cancelling the coroutine stops it between chunks. A file that ends before
     * its size is an error (never a silent short copy). Failures are [FilesError].
     */
    suspend fun download(backend: FilesBackend, space: String, item: FileItem, out: OutputStream, onProgress: (Float) -> Unit) {
        var offset = 0L
        val check = io.github.enricof64.eri.files.ContentCheck(item.hash)
        onProgress(0f)
        while (offset < item.size) {
            currentCoroutineContext().ensureActive()
            // a piece of another revision (the file was replaced meanwhile) is an error, never mixed in
            val chunk = backend.readContentOf(space, item.id, item.etag, offset, minOf(CHUNK, item.size - offset))
            if (chunk.isEmpty()) throw FilesError.SizeMismatch("the file ended at $offset of ${item.size}")
            check.feed(chunk)
            out.write(chunk)
            offset += chunk.size
            onProgress((offset.toDouble() / item.size).toFloat().coerceIn(0f, 1f))
        }
        out.flush()
        check.verify()
        onProgress(1f)
    }
}
