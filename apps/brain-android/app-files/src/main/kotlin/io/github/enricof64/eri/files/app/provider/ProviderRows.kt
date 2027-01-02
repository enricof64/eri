// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files.app.provider

import android.provider.DocumentsContract.Document
import android.provider.DocumentsContract.Root
import io.github.enricof64.eri.files.Capabilities
import io.github.enricof64.eri.files.Capability
import io.github.enricof64.eri.files.FileItem
import io.github.enricof64.eri.files.FileKinds
import io.github.enricof64.eri.files.FilesAction
import io.github.enricof64.eri.files.FilesGate
import io.github.enricof64.eri.files.FilesNames
import io.github.enricof64.eri.files.PreviewKind
import io.github.enricof64.eri.files.Space
import io.github.enricof64.eri.files.SpaceChoices
import io.github.enricof64.eri.files.SpaceRole

/** One root of the roots list (a space of a profile), without any Android type. */
internal data class RootRow(
    val rootId: String, val documentId: String, val title: String, val summary: String?,
    val availableBytes: Long?, val capacityBytes: Long?, val flags: Int,
)

/** One document row. [size] is null for a folder. */
internal data class DocRow(val documentId: String, val name: String, val mime: String, val size: Long?, val lastModified: Long?, val flags: Int)

/**
 * What the system's lists show, and what they allow, as logic: the space's role and the backend's capabilities decide every flag, so a
 * read-only space is never a save target and its files offer no rename or delete. Pure: a tiny adapter fills the cursors.
 */
internal object ProviderRows {
    fun role(space: Space?): SpaceRole = when {
        space == null || space.folderOnly -> SpaceRole.READ
        else -> FilesGate.roleOf(space)
    }

    fun rootFlags(caps: Capabilities, role: SpaceRole): Int {
        var f = Root.FLAG_SUPPORTS_SEARCH or Root.FLAG_SUPPORTS_IS_CHILD
        if (FilesGate.allowed(FilesAction.UPLOAD, caps, role)) f = f or Root.FLAG_SUPPORTS_CREATE
        return f
    }

    fun root(profileId: String, space: Space, caps: Capabilities, summary: String?): RootRow {
        val quota = space.quotaBytes
        return RootRow(
            rootId = DocId.rootId(profileId, space.name), documentId = DocId.rootOf(profileId, space.name),
            title = SpaceChoices.readableName(space.name), summary = summary?.takeIf { it.isNotEmpty() },
            availableBytes = quota?.let { (it - space.usedBytes).coerceAtLeast(0) }, capacityBytes = quota,
            flags = rootFlags(caps, role(space)),
        )
    }

    /** The space's root folder as a document. Not renamable, not deletable, not movable. */
    fun spaceRoot(profileId: String, space: Space, caps: Capabilities): DocRow {
        var f = 0
        if (FilesGate.allowed(FilesAction.UPLOAD, caps, role(space))) f = f or Document.FLAG_DIR_SUPPORTS_CREATE
        return DocRow(DocId.rootOf(profileId, space.name), SpaceChoices.readableName(space.name), Document.MIME_TYPE_DIR, null, null, f)
    }

    fun flagsOf(item: FileItem, caps: Capabilities, role: SpaceRole): Int {
        var f = 0
        fun ok(a: FilesAction) = FilesGate.allowed(a, caps, role)
        if (item.isDir) { if (ok(FilesAction.UPLOAD)) f = f or Document.FLAG_DIR_SUPPORTS_CREATE }
        else {
            if (ok(FilesAction.UPLOAD)) f = f or Document.FLAG_SUPPORTS_WRITE
            if (Capability.THUMBNAILS in caps && thumbKind(item)) f = f or Document.FLAG_SUPPORTS_THUMBNAIL
        }
        if (ok(FilesAction.TRASH_ITEM)) f = f or Document.FLAG_SUPPORTS_DELETE
        if (ok(FilesAction.RENAME)) f = f or Document.FLAG_SUPPORTS_RENAME
        if (ok(FilesAction.MOVE)) f = f or Document.FLAG_SUPPORTS_MOVE
        // never FLAG_SUPPORTS_COPY (the server has no copy: the system reads and writes), never VIRTUAL_DOCUMENT or PARTIAL
        return f
    }

    private fun thumbKind(item: FileItem) = FileKinds.of(item.name).let { it == PreviewKind.IMAGE || it == PreviewKind.PDF || it == PreviewKind.VIDEO }

    fun thumbnailable(item: FileItem) = !item.isDir && thumbKind(item)

    fun item(profileId: String, space: String, item: FileItem, caps: Capabilities, role: SpaceRole, mime: (String, Boolean) -> String = { n, d -> ProviderMime.of(n, d) }): DocRow =
        DocRow(
            documentId = DocId.encode(profileId, space, item.id), name = item.name, mime = mime(item.name, item.isDir),
            size = if (item.isDir) null else item.size, lastModified = item.mtime.takeIf { it > 0 }?.let { it * 1000 },
            flags = flagsOf(item, caps, role),
        )

    /** What a folder shows: hidden names are skipped; folders first, then names without regard to case (as the app's list). */
    fun ordered(items: List<FileItem>): List<FileItem> =
        items.filter { !FilesNames.isHidden(it.name) }.sortedWith(compareBy<FileItem>({ !it.isDir }, { it.name.lowercase() }, { it.name }))
}
