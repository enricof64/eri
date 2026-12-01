// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.text

/**
 * The inline Markdown tree: ONE parser for the wiki, the notes preview, project docs and chat answers.
 * It nests properly (`**Unknown is `null`, never `0`.**` is a Strong that holds two Code spans, never
 * literal backticks) where the old regex pass could not. Pure and tolerant: whatever it cannot read stays text.
 */
sealed interface Inline {
    data class Text(val text: String) : Inline
    data class Strong(val children: List<Inline>) : Inline
    data class Em(val children: List<Inline>) : Inline
    data class Strike(val children: List<Inline>) : Inline
    data class Code(val text: String) : Inline
    data class Link(val children: List<Inline>, val url: String) : Inline
    data class Image(val alt: String, val url: String) : Inline
    /** `[^label]`: a reference to a footnote. */
    data class FootnoteRef(val label: String) : Inline
    /** `<br>` or a hard line break. */
    data object Break : Inline
}

object InlineMarkdown {
    private const val MAX_DEPTH = 8

    /** The inline tree of [src]. */
    fun parse(src: String): List<Inline> = Parser(src).run(0, src.length, 0)

    /** The visible text of [src] (markers dropped): titles in lists, outlines, accessibility labels. */
    fun plain(src: String): String = plain(parse(src))

    fun plain(nodes: List<Inline>): String = buildString {
        for (n in nodes) when (n) {
            is Inline.Text -> append(n.text)
            is Inline.Strong -> append(plain(n.children))
            is Inline.Em -> append(plain(n.children))
            is Inline.Strike -> append(plain(n.children))
            is Inline.Code -> append(n.text)
            is Inline.Link -> append(plain(n.children))
            is Inline.Image -> append(n.alt)
            is Inline.FootnoteRef -> append("[").append(n.label).append("]")
            Inline.Break -> append('\n')
        }
    }

    private val URL_END = Regex("""[^\s<>()\[\]]+[^\s<>()\[\].,;:!?'"]""")

    private class Parser(val s: String) {
        fun run(from: Int, to: Int, depth: Int): List<Inline> {
            val out = ArrayList<Inline>()
            val text = StringBuilder()
            fun flush() { if (text.isNotEmpty()) { out += Inline.Text(text.toString()); text.clear() } }
            var i = from
            while (i < to) {
                val c = s[i]
                // escape
                if (c == '\\' && i + 1 < to && s[i + 1] in "\\`*_{}[]()#+-.!|~<>") { text.append(s[i + 1]); i += 2; continue }
                if (c == '`') {
                    val run = runLength(i, '`', to)
                    val close = findBacktickClose(i + run, run, to)
                    if (close >= 0) {
                        flush()
                        var code = s.substring(i + run, close)
                        if (code.length > 1 && code.startsWith(" ") && code.endsWith(" ") && code.isNotBlank()) code = code.substring(1, code.length - 1)
                        out += Inline.Code(code.replace('\n', ' '))
                        i = close + run; continue
                    }
                    text.append(s, i, i + run); i += run; continue
                }
                if (depth < MAX_DEPTH) {
                    if (c == '*' || c == '_' || c == '~') {
                        val m = emphasis(i, to, depth)
                        if (m != null) { flush(); out += m.first; i = m.second; continue }
                    }
                    if (c == '!' && i + 1 < to && s[i + 1] == '[') {
                        val l = bracketLink(i + 1, to, depth, image = true)
                        if (l != null) { flush(); out += l.first; i = l.second; continue }
                    }
                    if (c == '[') {
                        if (i + 1 < to && s[i + 1] == '^') {
                            val e = s.indexOf(']', i + 2)
                            if (e in (i + 3)..<to && s.substring(i + 2, e).none { it.isWhitespace() }) {
                                flush(); out += Inline.FootnoteRef(s.substring(i + 2, e)); i = e + 1; continue
                            }
                        }
                        val l = bracketLink(i, to, depth, image = false)
                        if (l != null) { flush(); out += l.first; i = l.second; continue }
                    }
                }
                if (c == '<' && s.startsWith("<br", i)) {
                    val e = s.indexOf('>', i)
                    if (e in i..<to && s.substring(i + 3, e).trim().trim('/').isEmpty()) { flush(); out += Inline.Break; i = e + 1; continue }
                }
                if ((c == 'h') && (s.startsWith("http://", i) || s.startsWith("https://", i)) && (i == from || !s[i - 1].isLetterOrDigit())) {
                    val m = URL_END.matchAt(s, i + (if (s.startsWith("https", i)) 8 else 7))
                    if (m != null && m.range.last < to) {
                        flush()
                        val url = s.substring(i, m.range.last + 1)
                        out += Inline.Link(listOf(Inline.Text(url)), url)
                        i = m.range.last + 1; continue
                    }
                }
                text.append(c); i++
            }
            flush()
            return out
        }

        private fun runLength(at: Int, ch: Char, to: Int): Int { var n = 0; while (at + n < to && s[at + n] == ch) n++; return n }

        private fun findBacktickClose(from: Int, run: Int, to: Int): Int {
            var i = from
            while (i < to) {
                if (s[i] == '`') {
                    val n = runLength(i, '`', to)
                    if (n == run) return i
                    i += n
                } else i++
            }
            return -1
        }

        /** `**`, `*`, `__`, `_`, `~~` and `***` at [i]: the node and where it ends, or null when nothing closes it. */
        private fun emphasis(i: Int, to: Int, depth: Int): Pair<Inline, Int>? {
            val c = s[i]
            val run = runLength(i, c, to)
            if (c == '~') {
                if (run < 2) return null
                return wrap(i, 2, "~~", to, depth) { Inline.Strike(it) }
            }
            // an opener is followed by a non-space
            fun openOk(len: Int): Boolean = i + len < to && !s[i + len].isWhitespace()
            if (c == '_' && i > 0 && s[i - 1].isLetterOrDigit()) return null // snake_case, intraword
            if (run >= 3 && openOk(3)) {
                val close = findClose(i + 3, c.toString().repeat(3), to, c)
                if (close >= 0) return Inline.Strong(listOf(Inline.Em(run(i + 3, close, depth + 1)))) to close + 3
            }
            if (run >= 2 && openOk(2)) {
                val w = wrap(i, 2, c.toString().repeat(2), to, depth) { Inline.Strong(it) }
                if (w != null) return w
            }
            if (run >= 1 && openOk(1) && (run == 1 || run >= 2)) {
                // for `**x`-unclosed, fall through to a single-marker try only when exactly one marker stands here
                if (run == 1) return wrap(i, 1, c.toString(), to, depth) { Inline.Em(it) }
            }
            return null
        }

        private fun wrap(i: Int, len: Int, marker: String, to: Int, depth: Int, make: (List<Inline>) -> Inline): Pair<Inline, Int>? {
            if (i + len >= to || s[i + len].isWhitespace()) return null
            val close = findClose(i + len, marker, to, marker[0])
            if (close < 0 || close == i + len) return null
            return make(run(i + len, close, depth + 1)) to close + len
        }

        /**
         * The index of the closing [marker] after [from]: a marker that stands after a non-space, skipping code spans, link
         * targets and (for one marker) pairs of the doubled one, so `*a **b** c*` closes at the right star.
         */
        private fun findClose(from: Int, marker: String, to: Int, ch: Char): Int {
            var i = from
            while (i < to) {
                val c = s[i]
                if (c == '\\') { i += 2; continue }
                if (c == '`') {
                    val n = runLength(i, '`', to)
                    val close = findBacktickClose(i + n, n, to)
                    i = if (close >= 0) close + n else i + n
                    continue
                }
                if (c == ']' && i + 1 < to && s[i + 1] == '(') {
                    val e = closeParen(i + 1, to)
                    if (e >= 0) { i = e + 1; continue }
                }
                if (c == ch) {
                    val n = runLength(i, ch, to)
                    val canClose = i > from && !s[i - 1].isWhitespace() && !(ch == '_' && i + n < to && s[i + n].isLetterOrDigit())
                    val m = marker.length
                    if (canClose) {
                        // `*a **b***`: of three stars the last one closes the single emphasis; a lone pair inside it is skipped
                        if (n == m) return i
                        if (n > m && (m != 1 || n >= 3)) return i + n - m
                    }
                    i += n; continue
                }
                i++
            }
            return -1
        }

        /** Index of the `)` that closes the `(` at [open], balancing inner parentheses, or -1. */
        private fun closeParen(open: Int, to: Int): Int {
            var depth = 0
            var i = open
            while (i < to) {
                when (s[i]) {
                    '\\' -> i++
                    '(' -> depth++
                    ')' -> { depth--; if (depth == 0) return i }
                    '\n' -> if (i + 1 < to && s[i + 1] == '\n') return -1
                }
                i++
            }
            return -1
        }

        /** `[text](url "title")` (or `![alt](url)`) starting at the `[` at [open]. */
        private fun bracketLink(open: Int, to: Int, depth: Int, image: Boolean): Pair<Inline, Int>? {
            var d = 0
            var i = open
            var close = -1
            while (i < to) {
                val c = s[i]
                if (c == '\\') { i += 2; continue }
                if (c == '`') {
                    val n = runLength(i, '`', to)
                    val cl = findBacktickClose(i + n, n, to)
                    i = if (cl >= 0) cl + n else i + n
                    continue
                }
                if (c == '[') d++
                if (c == ']') { d--; if (d == 0) { close = i; break } }
                i++
            }
            if (close < 0 || close + 1 >= to || s[close + 1] != '(') return null
            val end = closeParen(close + 1, to)
            if (end < 0) return null
            var target = s.substring(close + 2, end).trim()
            // an optional "title" after the address
            val q = target.indexOf(" \"")
            if (q > 0 && target.endsWith("\"")) target = target.substring(0, q)
            target = target.trim().removeSurrounding("<", ">")
            if (target.isEmpty() && !image) return null
            val label = s.substring(open + 1, close)
            return if (image) Inline.Image(label, target) to end + 1
            else Inline.Link(run(open + 1, close, depth + 1), target) to end + 1
        }
    }
}
