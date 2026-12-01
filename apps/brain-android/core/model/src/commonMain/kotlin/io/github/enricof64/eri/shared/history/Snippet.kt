// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.history

/** A piece of a search snippet: plain text or a match. */
data class SnippetPart(val text: String, val highlighted: Boolean)

/**
 * Search snippets (SPEC §16.3): escaped HTML whose only markup is `<mark>…</mark>`
 * around the matches. Parsed into parts and unescaped; any other tag is shown as
 * text (never interpreted), so a hostile snippet cannot inject markup.
 */
object Snippet {
    fun parse(html: String?): List<SnippetPart> {
        if (html.isNullOrEmpty()) return emptyList()
        val out = mutableListOf<SnippetPart>()
        var i = 0
        var marked = false
        val buf = StringBuilder()
        fun flush() {
            if (buf.isNotEmpty()) {
                val text = unescape(buf.toString())
                val last = out.lastOrNull()
                if (last != null && last.highlighted == marked) out[out.lastIndex] = last.copy(text = last.text + text)
                else out += SnippetPart(text, marked)
                buf.clear()
            }
        }
        while (i < html.length) {
            when {
                html.startsWith("<mark>", i) -> { flush(); marked = true; i += 6 }
                html.startsWith("</mark>", i) -> { flush(); marked = false; i += 7 }
                else -> { buf.append(html[i]); i++ }
            }
        }
        flush()
        return out
    }

    fun plain(html: String?): String = parse(html).joinToString("") { it.text }

    private val entity = Regex("&(#x[0-9a-fA-F]+|#[0-9]+|amp|lt|gt|quot|apos);")

    fun unescape(s: String): String = entity.replace(s) { m ->
        val e = m.groupValues[1]
        when {
            e == "amp" -> "&"
            e == "lt" -> "<"
            e == "gt" -> ">"
            e == "quot" -> "\""
            e == "apos" -> "'"
            e.startsWith("#x") -> e.drop(2).toIntOrNull(16)?.let { codePoint(it) } ?: m.value
            else -> e.drop(1).toIntOrNull()?.let { codePoint(it) } ?: m.value
        }
    }

    private fun codePoint(cp: Int): String? = when {
        cp < 0 || cp > 0x10FFFF -> null
        cp < 0x10000 -> cp.toChar().toString()
        else -> {
            val v = cp - 0x10000
            charArrayOf((0xD800 + (v shr 10)).toChar(), (0xDC00 + (v and 0x3FF)).toChar()).concatToString()
        }
    }
}
