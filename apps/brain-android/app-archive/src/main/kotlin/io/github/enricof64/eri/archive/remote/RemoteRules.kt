// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.archive.remote

/** Small pure rules of the file-server screens. */
object RemoteRules {
    /** [name] if it is not in [taken] (compared without case, like most servers), else `stem (2).ext`, `stem (3).ext`... Nothing is ever replaced. */
    fun uniqueAmong(name: String, taken: Collection<String>): String {
        val lower = taken.map { it.lowercase() }.toSet()
        if (name.lowercase() !in lower) return name
        val dot = name.lastIndexOf('.').takeIf { it > 0 } ?: name.length
        val stem = name.substring(0, dot)
        val ext = name.substring(dot)
        var n = 2
        while (true) {
            val c = "$stem ($n)$ext"
            if (c.lowercase() !in lower) return c
            n++
        }
    }

    /** The path of a child: [folder] may be empty. */
    fun child(folder: String, name: String): String = if (folder.isEmpty()) name else "$folder/$name"

    /** The name of the copy in the app's cache: the place and the path keep two files with the same name apart, and no slash gets through. */
    fun cacheName(placeId: String, path: String): String {
        val safe = path.replace(Regex("[^A-Za-z0-9._-]"), "_").takeLast(90)
        return placeId.filter { it.isLetterOrDigit() }.take(12) + "-" + safe
    }
}
