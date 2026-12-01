// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.text

/**
 * Inline citation markers of a chat answer (SPEC §37.1). The server writes
 * `[n]` right after a claim; `n` is the number of a source in the answer's
 * `sources`. [mark] turns each known `[n]` outside code (fenced blocks and
 * inline spans) into a private token that survives the Markdown parsing, and
 * the renderer draws the tokens as small number chips ([pieces]). An `[n]`
 * whose number is not a source stays plain text.
 */
object CitationMarkers {
    /** Private-use characters around the number: never typed, never in a model's text. */
    const val START = ''
    const val END = ''

    /** `[n]`, optionally followed by a `(https://…)` some models append (the server normally strips it). */
    private val MARKER = Regex("""\[(\d{1,3})](\(https?://[^)\s]*\))?""")
    private val TOKEN = Regex("$START(\\d{1,3})$END")

    sealed interface Piece {
        data class Text(val text: String) : Piece
        data class Cite(val n: Int) : Piece
    }

    /** [md] with every `[n]` (n in [known]) outside code replaced by a token. */
    fun mark(md: String, known: Set<Int>): String {
        if (known.isEmpty() || '[' !in md) return md
        val out = StringBuilder(md.length)
        var fenced = false
        md.split('\n').forEachIndexed { i, line ->
            if (i > 0) out.append('\n')
            // same rule as the parser (parseMarkdown): a line starting with ``` opens or closes a block
            when {
                line.trimStart().startsWith("```") -> { fenced = !fenced; out.append(line) }
                fenced -> out.append(line)
                else -> markLine(line, known, out)
            }
        }
        return out.toString()
    }

    /** The source numbers [md] cites, in order of first use (code ignored, unknown numbers dropped). */
    fun cited(md: String, known: Set<Int>): List<Int> =
        TOKEN.findAll(mark(md, known)).map { it.groupValues[1].toInt() }.distinct().toList()

    /** A marked text split into plain text and citation chips, in order. */
    fun pieces(text: String): List<Piece> {
        if (START !in text) return listOf(Piece.Text(text))
        val out = mutableListOf<Piece>()
        var last = 0
        for (m in TOKEN.findAll(text)) {
            if (m.range.first > last) out += Piece.Text(text.substring(last, m.range.first))
            out += Piece.Cite(m.groupValues[1].toInt())
            last = m.range.last + 1
        }
        if (last < text.length) out += Piece.Text(text.substring(last))
        return out
    }

    /** One line outside fenced code: inline code spans (`` `…` ``, ``` ``…`` ```) are copied as they are. */
    private fun markLine(line: String, known: Set<Int>, out: StringBuilder) {
        var i = 0
        var plainFrom = 0
        while (i < line.length) {
            if (line[i] != '`') { i++; continue }
            var run = 0
            while (i + run < line.length && line[i + run] == '`') run++
            val close = closingRun(line, i + run, run)
            if (close < 0) { i += run; continue }   // an unmatched backtick is plain text
            markPlain(line.substring(plainFrom, i), known, out)
            out.append(line, i, close + run)
            i = close + run
            plainFrom = i
        }
        markPlain(line.substring(plainFrom), known, out)
    }

    /** Index of the next run of exactly [run] backticks from [from], or -1. */
    private fun closingRun(line: String, from: Int, run: Int): Int {
        var j = from
        while (j < line.length) {
            if (line[j] != '`') { j++; continue }
            var k = 0
            while (j + k < line.length && line[j + k] == '`') k++
            if (k == run) return j
            j += k
        }
        return -1
    }

    private fun markPlain(s: String, known: Set<Int>, out: StringBuilder) {
        if ('[' !in s) { out.append(s); return }
        out.append(MARKER.replace(s) { m ->
            val n = m.groupValues[1].toInt()
            if (n in known) "$START$n$END" else m.value
        })
    }
}
