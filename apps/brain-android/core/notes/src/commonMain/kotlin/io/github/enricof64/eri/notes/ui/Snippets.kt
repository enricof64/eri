// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.notes.ui

import io.github.enricof64.eri.notes.data.LocalNote
import io.github.enricof64.eri.notes.sync.NoteTitles

/** The text under the title: the note without its first line, Markdown marks dropped. */
fun snippetOf(n: LocalNote): String {
    val lines = n.content.lines().map { it.trim() }.filter { it.isNotEmpty() }
    val rest = if (lines.isNotEmpty() && NoteTitles.fromContent(lines.first()) == n.title) lines.drop(1) else lines
    return rest.filterNot { it.startsWith("![") }.take(4)
        .joinToString(" · ") { it.replace(Regex("""^(#{1,6}\s+|[-*+]\s+\[[ xX]]\s+|[-*+]\s+|>\s*)"""), "").replace(Regex("""[*_`]+"""), "") }
}
