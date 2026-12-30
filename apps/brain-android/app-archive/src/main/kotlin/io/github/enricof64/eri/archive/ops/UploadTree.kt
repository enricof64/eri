// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.archive.ops

import java.io.File
import java.nio.file.Files

/**
 * What it takes to send a folder of the phone to ERI Files: the folders to create first (parents before children), then the files.
 * The upload queue sends files; the folders are made with the write controller of `:core:files`. A link is skipped, never followed, and
 * a path outside the folder cannot appear.
 */
object UploadTree {
    sealed interface Step {
        /** Make [name] inside [parent] (a path relative to where the paste lands, "" is that folder itself). */
        data class Mkdir(val parent: String, val name: String) : Step
        /** Send [file] into [parent]. */
        data class Put(val parent: String, val file: File) : Step
    }

    /** The steps for [src] (a file, or a folder with everything in it), landing in the folder the person is in. Order: a folder before what it holds. */
    fun steps(src: File, limit: Int = 5000): List<Step> {
        val out = ArrayList<Step>()
        fun walk(f: File, parent: String) {
            if (out.size >= limit || Files.isSymbolicLink(f.toPath())) return
            if (f.isDirectory) {
                out += Step.Mkdir(parent, f.name)
                val here = if (parent.isEmpty()) f.name else "$parent/${f.name}"
                (f.listFiles() ?: return).sortedBy { it.name }.forEach { walk(it, here) }
            } else if (f.isFile) out += Step.Put(parent, f)
        }
        walk(src, "")
        return out
    }
}
