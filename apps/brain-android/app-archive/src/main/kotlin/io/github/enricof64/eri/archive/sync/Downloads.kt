// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.archive.sync

/** The label of a device: the badge in the merged list and the name of its subfolder. Never a person's name; the app suggests the platform. */
object DeviceLabel {
    const val DEFAULT = "Android"
    private const val MAX = 24

    /** Letters, digits, space, `-` and `_`; trimmed, at most 24 characters; anything else (a slash, a dot, control characters) is dropped. */
    fun clean(raw: String): String {
        val kept = raw.filter { it.isLetterOrDigit() || it == ' ' || it == '-' || it == '_' }.trim().take(MAX).trim()
        return kept.ifEmpty { DEFAULT }
    }
}

/** Where the downloads of all devices are kept in the space: `Downloads/<label>/...`. */
object DownloadsArea {
    const val ROOT = "Downloads"
    fun folderFor(label: String) = "$ROOT/${DeviceLabel.clean(label)}"
}

/** A file this phone has in its Download folder. [path] is relative to it. */
data class LocalFile(val path: String, val size: Long, val modified: Long)

/** A file the server holds under `Downloads/<device>/`. [path] is relative to that device's folder; [modified] is Unix seconds. */
data class RemoteFile(val device: String, val id: String, val path: String, val size: Long, val modified: Long)

/** One row of the merged list. [serverId] is set for a row that is only on the server: tapping it fetches the file. */
data class DownloadRow(
    val badge: String,
    val path: String,
    val size: Long,
    /** Unix seconds. */
    val modified: Long,
    val serverId: String?,
) {
    val onServerOnly: Boolean get() = serverId != null
    val name: String get() = path.substringAfterLast('/')
}

/** The merged list of owner decision 1 and 2 (spec 1000.10): ONE list, the badge from the subfolder name, other devices' files server-only. */
object DownloadsMerge {
    private val known = listOf("Mac", "Android", "iPhone")

    /** `mac` and `MAC` read as `Mac`; a label that is not one of the three stays as typed. */
    fun badge(folderName: String): String = known.firstOrNull { it.equals(folderName, ignoreCase = true) } ?: folderName

    fun merge(own: String, local: List<LocalFile>, remote: List<RemoteFile>, showHidden: Boolean): List<DownloadRow> {
        val ownBadge = badge(own)
        val rows = ArrayList<DownloadRow>()
        val localPaths = HashSet<String>()
        for (f in local) {
            localPaths += f.path
            rows += DownloadRow(ownBadge, f.path, f.size, f.modified / 1000, serverId = null)
        }
        for (r in remote) {
            val mine = badge(r.device) == ownBadge
            // a file of this phone that is also on the server is one row (the local one); a copy of this phone's file that the person
            // deleted here stays on the server (owner decision 3) and shows as server-only
            if (mine && r.path in localPaths) continue
            rows += DownloadRow(badge(r.device), r.path, r.size, r.modified, serverId = r.id)
        }
        val visible = if (showHidden) rows else rows.filterNot { row -> row.path.split('/').any { it.startsWith(".") } }
        return visible.sortedWith(compareByDescending<DownloadRow> { it.modified }.thenBy { it.badge }.thenBy { it.path })
    }
}
