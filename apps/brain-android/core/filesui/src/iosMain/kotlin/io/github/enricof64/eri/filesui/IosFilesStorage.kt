// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

/**
 * What the app may delete from disk when a profile signs out (the names come from `FilesOwnerData.wipe`). The folders are the ones
 * [IosLocalFileHost] writes; a name that would leave them is ignored, so a damaged index can never delete another file of the app.
 */
object IosFilesStorage {
    /** A downloaded copy, named `<revision>/<file>` in the index: the whole revision folder goes. */
    fun dropLocalCopy(file: String) {
        val folder = file.substringBefore('/')
        if (folder.isEmpty() || ".." in folder) return
        IosFiles.delete(IosFiles.appDir("local") + "/" + folder)
    }

    /** A staged upload source (`outgoing/<id>/<name>`): its folder goes. */
    fun dropOutgoing(ref: String) {
        val root = IosFiles.appDir("outgoing") + "/"
        if (!ref.startsWith(root) || ".." in ref) return
        val id = ref.removePrefix(root).substringBefore('/')
        if (id.isNotEmpty()) IosFiles.delete(root + id)
    }

    /** The kept office previews (the server makes them again on the next open). */
    fun dropPreviews() { IosFiles.delete(IosFiles.appDir("preview")) }
}
