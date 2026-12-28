// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

/**
 * The shared Downloads of a person's devices: ONE place on the server, one subfolder per device, and the subfolder name is the badge.
 * No server wire type is involved (a device's tag is the name of its folder), so every client (Android, iOS, the Mac app, the web page)
 * reads and writes the same layout. Decision record: docs/dev/eri-files-downloads.md.
 *
 * Canonical place: `<space>/Da sistemare/Downloads/<device>/...` (spec 1000.10, eri-files-shared-folders.md target "F").
 * Older Android builds wrote `<space>/Downloads/<device>/...` at the space root; that place is still READ (never moved or deleted by us)
 * so those rows do not vanish.
 */
object DownloadsArea {
    /** The folder names, outermost first. */
    val SEGMENTS = listOf("Da sistemare", "Downloads")
    private const val LEGACY_ROOT = "Downloads"
    val LEGACY_SEGMENTS = listOf(LEGACY_ROOT)

    /** `Da sistemare/Downloads/<label>`: the path the sync engine is given (`--folder`). */
    fun folderFor(label: String, fallback: String = DeviceLabel.DEFAULT) = (SEGMENTS + DeviceLabel.clean(label, fallback)).joinToString("/")

    /** The same as segments, for the code that makes each folder in turn. */
    fun segmentsFor(label: String, fallback: String = DeviceLabel.DEFAULT) = SEGMENTS + DeviceLabel.clean(label, fallback)
}

/**
 * The label of a device: the badge in the merged list and the name of its subfolder. Never a person's name; an app suggests its platform.
 * One rule for every platform, so two clients never disagree on the folder name of the same device.
 */
object DeviceLabel {
    const val MAC = "Mac"
    const val ANDROID = "Android"
    const val IPHONE = "iPhone"

    /** Attachments saved from ERI Mail: not a device, a source. */
    const val MAIL = "Mail"
    const val DEFAULT = "Device"
    private const val MAX = 24

    /** The labels with a name of their own in the badge. */
    val KNOWN = listOf(MAC, ANDROID, IPHONE, MAIL)

    /** Letters, digits, space, `-` and `_`; trimmed, at most 24 characters; anything else (a slash, a dot, control characters) is dropped. */
    fun clean(raw: String, fallback: String = DEFAULT): String {
        val kept = raw.filter { it.isLetterOrDigit() || it == ' ' || it == '-' || it == '_' }.trim().take(MAX).trim()
        return kept.ifEmpty { fallback }
    }
}

/** A download this device has in its own downloads folder. [path] is relative to it; [modified] is Unix milliseconds (as `File.lastModified`). */
data class LocalDownload(val path: String, val size: Long, val modified: Long)

/** A file the server holds under a device folder. [path] is relative to that device's folder; [modified] is Unix seconds. */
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

/** The merged list of owner decisions 1 and 2 (spec 1000.10): ONE list, the badge from the subfolder name, other devices' files server-only. */
object DownloadsMerge {
    /** `mac` and `MAC` read as `Mac`; a label that is not a known one stays as typed. */
    fun badge(folderName: String): String = DeviceLabel.KNOWN.firstOrNull { it.equals(folderName, ignoreCase = true) } ?: folderName

    /** [own]: this device's label; [local]: what it holds; [remote]: what the server holds, every device; hidden files only when [showHidden]. */
    fun merge(own: String, local: List<LocalDownload>, remote: List<RemoteFile>, showHidden: Boolean): List<DownloadRow> {
        val ownBadge = badge(own)
        val rows = ArrayList<DownloadRow>()
        val localPaths = HashSet<String>()
        for (f in local) {
            localPaths += f.path
            rows += DownloadRow(ownBadge, f.path, f.size, f.modified / 1000, serverId = null)
        }
        for (r in remote) {
            val mine = badge(r.device) == ownBadge
            // a file of this device that is also on the server is one row (the local one); a copy of this device's file that the person
            // deleted here stays on the server (owner decision 3) and shows as server-only
            if (mine && r.path in localPaths) continue
            rows += DownloadRow(badge(r.device), r.path, r.size, r.modified, serverId = r.id)
        }
        val visible = if (showHidden) rows else rows.filterNot { row -> row.path.split('/').any { it.startsWith(".") } }
        return visible.sortedWith(compareByDescending<DownloadRow> { it.modified }.thenBy { it.badge }.thenBy { it.path })
    }

    /** The same rows grouped by badge, this device first, then the others in name order (what a desktop list shows as sections). */
    fun grouped(own: String, rows: List<DownloadRow>): List<Pair<String, List<DownloadRow>>> {
        val ownBadge = badge(own)
        return rows.groupBy { it.badge }.toList().sortedWith(compareBy({ it.first != ownBadge }, { it.first.lowercase() }))
    }
}

/** Reading and preparing the Downloads area of a space on the server. */
object DownloadsRemote {
    /** Caps so a huge tree cannot run away: files in all, depth below a device folder. */
    const val MAX_FILES = 5000
    const val MAX_DEPTH = 4

    /**
     * Every file the server holds in the Downloads area, canonical place first, then the legacy one. The same device and path in both
     * places is ONE row (the canonical copy wins). A missing area is an empty list, never an error.
     */
    suspend fun read(b: FilesBackend, space: String): List<RemoteFile> {
        val out = ArrayList<RemoteFile>()
        for (segments in listOf(DownloadsArea.SEGMENTS, DownloadsArea.LEGACY_SEGMENTS)) {
            val root = findFolder(b, space, segments) ?: continue
            for (dev in listAll(b, space, root).filter { it.isDir }) {
                val seen = HashSet<String>()
                out.filter { it.device == dev.name }.mapTo(seen) { it.path }
                walk(b, space, dev.id, "", 0, dev.name, seen, out)
            }
        }
        return out
    }

    private suspend fun walk(b: FilesBackend, space: String, id: String, prefix: String, depth: Int, device: String, seen: Set<String>, out: MutableList<RemoteFile>) {
        for (it in listAll(b, space, id)) {
            if (it.isDir) { if (depth < MAX_DEPTH) walk(b, space, it.id, prefix + it.name + "/", depth + 1, device, seen, out) }
            else if (out.size < MAX_FILES && (prefix + it.name) !in seen) out += RemoteFile(device, it.id, prefix + it.name, it.size, it.mtime)
        }
    }

    private suspend fun listAll(b: FilesBackend, space: String, parent: String?): List<FileItem> {
        val all = ArrayList<FileItem>()
        var after: String? = null
        do {
            val page = b.listFolder(space, parent, after)
            all += page.items
            after = page.next
        } while (after != null)
        return all
    }

    private suspend fun findFolder(b: FilesBackend, space: String, segments: List<String>): String? {
        var parent: String? = null
        for (name in segments) parent = listAll(b, space, parent).firstOrNull { it.isDir && it.name == name }?.id ?: return null
        return parent
    }

    /** The id of this device's folder in [space]: made, with the folders above it, when missing (a second call finds them). */
    suspend fun ensureDeviceFolder(b: FilesBackend, space: String, label: String, fallback: String = DeviceLabel.DEFAULT): String =
        RemoteFolders.ensure(b, space, DownloadsArea.segmentsFor(label, fallback))
}

/** The folders of the server a setup needs: found by name, made when missing (a second run finds them). */
object RemoteFolders {
    /** The id of the folder at [segments] in [space], creating each missing one. */
    suspend fun ensure(backend: FilesBackend, space: String, segments: List<String>): String {
        var parent: String? = null
        var path = ""
        for (name in segments) {
            path = FilePath.child(path, name)
            parent = find(backend, space, parent, name) ?: run {
                when (val r = backend.apply(space, listOf(FileOp.Mkdir(OpIds.newId(), path))).single()) {
                    is OpOutcome.Done -> r.item.id
                    // made by another device a moment ago: it is there now
                    is OpOutcome.Failed -> if (r.error is FilesError.NameExists) find(backend, space, parent, name) ?: throw r.error else throw r.error
                }
            }
        }
        return parent ?: error("no folder name")
    }

    private suspend fun find(backend: FilesBackend, space: String, parent: String?, name: String): String? {
        var after: String? = null
        do {
            val page: FolderPage = backend.listFolder(space, parent, after)
            page.items.firstOrNull { it.isDir && it.name == name }?.let { return it.id }
            after = page.next
        } while (after != null)
        return null
    }
}
