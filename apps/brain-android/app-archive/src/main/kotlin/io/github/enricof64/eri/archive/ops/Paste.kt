// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.archive.ops

import io.github.enricof64.eri.files.Capabilities
import io.github.enricof64.eri.files.Entry
import io.github.enricof64.eri.files.FilesAction
import io.github.enricof64.eri.files.FilesGate
import io.github.enricof64.eri.files.SpaceRole

/** The clipboard works across places (spec 1000, slice A3): what was copied or cut, and where from. */
enum class ClipMode { COPY, MOVE }

sealed interface ClipSource {
    /** Paths relative to the volume [root] (an absolute path of the volume), `/` separators. */
    data class Phone(val root: String, val paths: List<String>) : ClipSource
    /** Items of one space of one profile, as the server listed them (each with its path in the space). */
    data class Erif(val profile: String, val space: String, val entries: List<Entry>) : ClipSource {
        val folderIds: Set<String> get() = entries.filter { it.item.isDir }.map { it.item.id }.toSet()
    }
}

data class Clip(val mode: ClipMode, val source: ClipSource) {
    val count: Int get() = when (source) { is ClipSource.Phone -> source.paths.size; is ClipSource.Erif -> source.entries.size }
}

/** Where the person pastes. */
sealed interface PasteTarget {
    data class Phone(val root: String) : PasteTarget
    data class Erif(val profile: String, val space: String, val role: SpaceRole, val caps: Capabilities, val inSharedFolder: Boolean) : PasteTarget
    /** A file server of the house (WebDAV, SMB): only an upload from the phone lands there. */
    data object Remote : PasteTarget
}

/** What a paste turns into. [originalsStay] is true when the person asked to MOVE but the places differ: the result is a copy, and the screen says so. */
enum class PasteKind { LOCAL_COPY, LOCAL_MOVE, UPLOAD, DOWNLOAD, ERIF_MOVE, NOT_ALLOWED_HERE, NOT_SUPPORTED }

data class PastePlan(val kind: PasteKind, val originalsStay: Boolean = false)

object Paste {
    /**
     * Decides what a paste is. Phone to ERI Files is an upload (the queue of `:core:files`); ERI Files to the phone is a download; inside
     * one space of ERI Files only a move exists (the server has no copy). Between places a «move» is never a delete of the original:
     * it is a copy and the original stays (owner-visible, said on screen). A folder of ERI Files cannot be fetched whole yet.
     */
    fun plan(clip: Clip, target: PasteTarget): PastePlan {
        val src = clip.source
        return when {
            src is ClipSource.Phone && target is PasteTarget.Phone ->
                PastePlan(if (clip.mode == ClipMode.MOVE) PasteKind.LOCAL_MOVE else PasteKind.LOCAL_COPY)
            src is ClipSource.Phone && target is PasteTarget.Erif ->
                if (target.inSharedFolder || !FilesGate.allowed(FilesAction.UPLOAD, target.caps, target.role)) PastePlan(PasteKind.NOT_ALLOWED_HERE)
                else PastePlan(PasteKind.UPLOAD, originalsStay = clip.mode == ClipMode.MOVE)
            src is ClipSource.Erif && target is PasteTarget.Phone ->
                if (src.folderIds.isNotEmpty()) PastePlan(PasteKind.NOT_SUPPORTED) else PastePlan(PasteKind.DOWNLOAD, originalsStay = clip.mode == ClipMode.MOVE)
            src is ClipSource.Erif && target is PasteTarget.Erif ->
                when {
                    src.profile != target.profile || src.space != target.space || clip.mode == ClipMode.COPY -> PastePlan(PasteKind.NOT_SUPPORTED)
                    target.inSharedFolder || !FilesGate.allowed(FilesAction.MOVE, target.caps, target.role) -> PastePlan(PasteKind.NOT_ALLOWED_HERE)
                    else -> PastePlan(PasteKind.ERIF_MOVE)
                }
            src is ClipSource.Phone && target is PasteTarget.Remote -> PastePlan(PasteKind.UPLOAD, originalsStay = clip.mode == ClipMode.MOVE)
            else -> PastePlan(PasteKind.NOT_SUPPORTED)
        }
    }

    /** The count and the first three names a confirmation shows before more than one file, or a folder, is deleted (spec 1000.7). */
    fun confirmNames(names: List<String>): Pair<Int, List<String>> = names.size to names.take(3)

    /** A confirmation is needed for more than one thing, or for any folder. A single file goes to the trash without asking (it can be put back). */
    fun needsConfirmation(count: Int, anyFolder: Boolean): Boolean = count > 1 || anyFolder
}
