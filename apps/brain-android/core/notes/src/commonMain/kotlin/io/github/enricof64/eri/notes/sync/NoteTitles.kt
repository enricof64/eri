// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.notes.sync

/** Titles the way Nextcloud Notes makes them: the first line of the text, without Markdown marks. */
object NoteTitles {
    const val MAX = 100

    private val leading = Regex("""^\s*(#{1,6}\s+|[-*+]\s+\[[ xX]]\s+|[-*+]\s+|>\s*|\d+[.)]\s+)""")

    /** The title for [content]; empty when the text has no words yet. */
    fun fromContent(content: String): String {
        val line = content.lineSequence().map { it.trim() }.firstOrNull { it.isNotEmpty() } ?: return ""
        val t = line.replace(leading, "").replace(Regex("""[*_`~]+"""), "")
            .replace('/', '-').replace('\\', '-').trim()
        return if (t.length <= MAX) t else t.take(MAX).trimEnd() + "…"
    }
}
