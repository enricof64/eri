// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.archive.app

/** One line of a folder listing. [path] is relative to the place's root, with `/` separators and no leading slash; "" is the root. */
data class ArchiveEntry(
    val name: String,
    val path: String,
    val isFolder: Boolean,
    val size: Long,
    /** Milliseconds since 1970, 0 when the system does not say. */
    val modified: Long,
    val hidden: Boolean,
)

enum class SortBy { NAME, DATE }

/** Why a folder could not be shown, in terms a screen turns into a sentence. */
enum class BrowseProblem { NOT_FOUND, NOT_A_FOLDER, DENIED, OUTSIDE, UNREACHABLE, AUTH }

sealed interface Listing {
    data class Ok(val entries: List<ArchiveEntry>) : Listing
    data class Failed(val problem: BrowseProblem) : Listing
}

/**
 * The small contract every place implements (spec 1000.1.2). A1 has the read side only: the write side (copy, move, delete) comes with
 * the file operations. A screen knows this interface, never `java.io.File`.
 */
interface ArchiveSource {
    fun list(path: String): Listing
}

/** The pure rules of the folder screen: sorting, hidden files, breadcrumb, the way up. Tested without a device. */
object BrowseRules {
    /** Folders first (always), then by name (case-insensitive, numbers in natural order) or by date, newest first. */
    fun arrange(entries: List<ArchiveEntry>, sort: SortBy, showHidden: Boolean): List<ArchiveEntry> {
        val shown = if (showHidden) entries else entries.filterNot { it.hidden }
        val byName = Comparator<ArchiveEntry> { a, b -> naturalCompare(a.name, b.name) }
        val order = when (sort) {
            SortBy.NAME -> byName
            SortBy.DATE -> compareByDescending<ArchiveEntry> { it.modified }.then(byName)
        }
        return shown.sortedWith(compareBy<ArchiveEntry> { !it.isFolder }.then(order))
    }

    /** `a10` after `a9`; letters compared without case. */
    fun naturalCompare(a: String, b: String): Int {
        var i = 0
        var j = 0
        while (i < a.length && j < b.length) {
            val x = a[i]
            val y = b[j]
            if (x.isDigit() && y.isDigit()) {
                var ei = i
                while (ei < a.length && a[ei].isDigit()) ei++
                var ej = j
                while (ej < b.length && b[ej].isDigit()) ej++
                val na = a.substring(i, ei).trimStart('0')
                val nb = b.substring(j, ej).trimStart('0')
                if (na.length != nb.length) return na.length - nb.length
                val c = na.compareTo(nb)
                if (c != 0) return c
                i = ei
                j = ej
            } else {
                val c = x.lowercaseChar().compareTo(y.lowercaseChar())
                if (c != 0) return c
                i++
                j++
            }
        }
        val rest = (a.length - i) - (b.length - j)
        return if (rest != 0) rest else a.compareTo(b)
    }

    /** The folder one level up; the root has none. */
    fun parent(path: String): String? = if (path.isEmpty()) null else path.substringBeforeLast('/', "")

    /** The names to show in the breadcrumb, root excluded. */
    fun crumbs(path: String): List<Pair<String, String>> {
        if (path.isEmpty()) return emptyList()
        val parts = path.split('/')
        return parts.indices.map { parts[it] to parts.take(it + 1).joinToString("/") }
    }

    /** A path made only of plain names: no `..`, no empty parts, no backslash, no NUL. */
    fun isPlain(path: String): Boolean =
        path.isEmpty() || path.split('/').none { it.isEmpty() || it == "." || it == ".." || '\\' in it || '\u0000' in it }

    /** The well-known folders shown first under *This phone* (spec 1000.2, screen 2), those that exist. */
    val knownFolders = listOf("Download", "Documents", "Pictures", "DCIM", "Music", "Movies")
}
