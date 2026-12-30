// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.archive.sync

import java.io.File

/** One copy the engine set aside because two devices changed the same file (docs/dev/eri-files-sync.md: `name (conflict <device> <date>).ext`). */
data class ConflictFile(val file: File, /** The name the file had before it was set aside. */ val originalName: String)

/**
 * The list of conflicts of a sync folder (spec 1000, slice A7). The engine writes a conflict copy as a plain file, so the app finds them
 * by name: no engine change is needed, and a file the person renamed is simply not a conflict any more.
 */
object Conflicts {
    private val pattern = Regex("""^(.+) \(conflict [^()]*\)(\.[^.]+)?$""")

    /** The original name of [name] when it is a conflict copy, else null. `a (conflict phone 2026-12-30).txt` -> `a.txt`. */
    fun originalName(name: String): String? {
        val m = pattern.matchEntire(name) ?: return null
        return m.groupValues[1] + m.groupValues[2]
    }

    /** Every conflict copy under [dir] (all levels, the engine's own folder left out), by name. */
    fun find(dir: File, limit: Int = 500): List<ConflictFile> =
        dir.walkTopDown().onEnter { it.name != ".eri-sync" }.filter { it.isFile }
            .mapNotNull { f -> originalName(f.name)?.let { ConflictFile(f, it) } }.take(limit).sortedBy { it.file.path }.toList()

    /**
     * «Keep this one»: the conflict copy becomes a normal file next to the original, under a free name (`a (2).txt` if `a.txt` is there:
     * nothing is replaced). Returns the new file, or null when it could not be renamed.
     */
    fun keepAsFile(c: ConflictFile): File? {
        val dir = c.file.parentFile ?: return null
        val target = File(dir, io.github.enricof64.eri.archive.ops.LocalOps.uniqueName(dir, c.originalName))
        return if (c.file.renameTo(target)) target else null
    }
}
