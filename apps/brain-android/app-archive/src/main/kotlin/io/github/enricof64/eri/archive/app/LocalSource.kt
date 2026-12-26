// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.archive.app

import java.io.File

/**
 * A folder tree of the phone (the primary volume, a card, a USB drive) read with plain files. It never leaves [root]: a path with `..`
 * is refused, and a link that points outside is refused after its real path is resolved. Needs all-files access for most of shared
 * storage; without it a listing answers [BrowseProblem.DENIED] and the screen explains.
 */
class LocalSource(private val root: File) : ArchiveSource {
    private val realRoot: File = runCatching { root.canonicalFile }.getOrDefault(root.absoluteFile)

    override fun list(path: String): Listing {
        if (!BrowseRules.isPlain(path)) return Listing.Failed(BrowseProblem.OUTSIDE)
        val dir = if (path.isEmpty()) realRoot else File(realRoot, path)
        val real = runCatching { dir.canonicalFile }.getOrNull() ?: return Listing.Failed(BrowseProblem.NOT_FOUND)
        if (real != realRoot && !real.path.startsWith(realRoot.path + File.separator)) return Listing.Failed(BrowseProblem.OUTSIDE)
        if (!real.exists()) return Listing.Failed(BrowseProblem.NOT_FOUND)
        if (!real.isDirectory) return Listing.Failed(BrowseProblem.NOT_A_FOLDER)
        val children = real.listFiles() ?: return Listing.Failed(BrowseProblem.DENIED)
        return Listing.Ok(
            children.map { f ->
                val folder = f.isDirectory
                ArchiveEntry(
                    name = f.name,
                    path = if (path.isEmpty()) f.name else "$path/${f.name}",
                    isFolder = folder,
                    size = if (folder) 0 else f.length(),
                    modified = f.lastModified(),
                    hidden = f.name.startsWith("."),
                )
            },
        )
    }

    /** The well-known folders that exist in this volume, in the order of [BrowseRules.knownFolders]. */
    fun knownFolders(): List<String> = BrowseRules.knownFolders.filter { File(realRoot, it).isDirectory }
}
