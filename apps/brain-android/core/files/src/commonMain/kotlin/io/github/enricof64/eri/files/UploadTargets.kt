// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

/** Where the "+" of the spaces list may put things: the spaces where the person writes, and which one is offered first. */
object UploadTargets {
    /** Spaces with a root where the role may upload, in the server's order; empty when the backend cannot write at all. */
    fun writable(spaces: List<Space>, caps: Capabilities): List<Space> =
        spaces.filter { !it.folderOnly && FilesGate.allowed(FilesAction.UPLOAD, caps, FilesGate.roleOf(it)) }

    /** The space the picker starts on: the last one used when it is still writable, else the only one, else none (the person chooses). */
    fun preselected(targets: List<Space>, last: String?): Space? =
        targets.firstOrNull { it.name == last } ?: targets.singleOrNull()
}
