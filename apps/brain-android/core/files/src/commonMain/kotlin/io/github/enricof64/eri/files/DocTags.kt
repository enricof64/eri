// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

/** The tags of a file as the person types them: separated by commas, lower case like the server keeps them, no empty or repeated one, at most [MAX]. */
object DocTags {
    const val MAX = 20

    fun parse(text: String): List<String> =
        text.split(',', ';', '\n').map { it.trim().lowercase() }.filter { it.isNotEmpty() }.distinct().take(MAX)

    fun format(tags: List<String>): String = tags.joinToString(", ")
}
