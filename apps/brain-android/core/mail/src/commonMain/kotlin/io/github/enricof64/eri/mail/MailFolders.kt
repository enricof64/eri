// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mail

/** One row of the folder list in the drawer. [path] is the full name (`Projects/2026`); [label] the last part; [depth] 0 for the top level. */
data class FolderNode(val folder: FolderInfo, val path: String, val label: String, val depth: Int, val hasChildren: Boolean)

object FolderTree {
    private val ROLE_ORDER = listOf("inbox", "drafts", "sent", "archive", "spam", "trash")

    /**
     * The folders as the drawer draws them: the standard ones first in a fixed order, then the person's own folders as a tree (a name with a
     * slash is a sub-folder of what is before it). A folder whose parent is in [collapsed] is left out; a missing parent changes nothing.
     */
    fun build(folders: List<FolderInfo>, collapsed: Set<String> = emptySet()): List<FolderNode> {
        val standard = folders.filter { it.role in ROLE_ORDER }.sortedBy { ROLE_ORDER.indexOf(it.role) }
            .map { FolderNode(it, it.name.ifBlank { it.id }, it.name.ifBlank { it.id }, 0, false) }
        val custom = folders.filter { it.role !in ROLE_ORDER }.map { it to it.name.ifBlank { it.id } }.sortedBy { it.second.lowercase() }
        val paths = custom.map { it.second }.toSet()
        val nodes = custom.filter { (_, p) -> ancestors(p).none { it in collapsed } }.map { (f, p) ->
            FolderNode(f, p, p.substringAfterLast('/'), p.count { it == '/' }, paths.any { it.startsWith("$p/") })
        }
        return standard + nodes
    }

    private fun ancestors(path: String): List<String> = path.split('/').dropLast(1).runningReduce { acc, s -> "$acc/$s" }
}
