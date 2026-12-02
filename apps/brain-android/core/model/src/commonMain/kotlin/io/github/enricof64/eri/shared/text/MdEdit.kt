// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.text

/** A text with its selection: what every edit of [MdEdit] takes and returns (offsets in UTF-16 units, [start] <= [end]). */
data class MdEditResult(val text: String, val start: Int, val end: Int = start)

/**
 * The text transforms behind the Markdown toolbar of the wiki editor: pure functions on (text, selection), so each button and
 * each keyboard rule is unit-tested without a screen. The dashboard has the same set in `js/wiki/md-edit.js`.
 */
object MdEdit {
    private val BULLET = Regex("""^(\s*)([-*+])\s(?:\[( |x|X)]\s)?""")
    private val NUMBER = Regex("""^(\s*)(\d{1,9})([.)])\s""")
    private val QUOTE = Regex("""^(\s*)>\s?""")
    private val HEADING = Regex("""^(#{1,6})\s""")

    private fun clamp(text: String, a: Int, b: Int): Pair<Int, Int> {
        val s = minOf(a, b).coerceIn(0, text.length)
        val e = maxOf(a, b).coerceIn(0, text.length)
        return s to e
    }

    // ── inline ───────────────────────────────────────────────────────────────

    /** Bold `**`, italic `*`, code `` ` ``, strike `~~`: wraps the selection; applied again, unwraps it; no selection → markers with the caret between. */
    fun wrap(text: String, a: Int, b: Int, open: String, close: String = open): MdEditResult {
        val (s, e) = clamp(text, a, b)
        // already wrapped just outside the selection
        if (s >= open.length && e + close.length <= text.length &&
            text.startsWith(open, s - open.length) && text.startsWith(close, e) && !(open == "*" && (text.getOrNull(s - 2) == '*' || text.getOrNull(e + 1) == '*'))
        ) {
            val out = text.removeRange(e, e + close.length).removeRange(s - open.length, s)
            return MdEditResult(out, s - open.length, e - open.length)
        }
        // already wrapped inside the selection
        val sel = text.substring(s, e)
        if (sel.length >= open.length + close.length && sel.startsWith(open) && sel.endsWith(close)) {
            val inner = sel.substring(open.length, sel.length - close.length)
            return MdEditResult(text.replaceRange(s, e, inner), s, s + inner.length)
        }
        val out = text.replaceRange(s, e, open + sel + close)
        return if (s == e) MdEditResult(out, s + open.length) else MdEditResult(out, s + open.length, e + open.length)
    }

    /** `[label](url)` around the selection (the word `link` when empty); the `url` is selected so the next typing replaces it. */
    fun link(text: String, a: Int, b: Int, url: String = "https://"): MdEditResult {
        val (s, e) = clamp(text, a, b)
        val label = text.substring(s, e).ifEmpty { "link" }
        val out = text.replaceRange(s, e, "[$label]($url)")
        val u = s + label.length + 3
        return MdEditResult(out, u, u + url.length)
    }

    /** `[[Title]]` at the caret (the open `[[fragment` is completed by WikiLogic.completeWikilink instead). */
    fun wikilink(text: String, a: Int, b: Int): MdEditResult {
        val (s, e) = clamp(text, a, b)
        val label = text.substring(s, e)
        val out = text.replaceRange(s, e, "[[$label]]")
        return if (label.isEmpty()) MdEditResult(out, s + 2) else MdEditResult(out, s + 2, s + 2 + label.length)
    }

    // ── lines ────────────────────────────────────────────────────────────────

    private fun lineRange(text: String, s: Int, e: Int): Pair<Int, Int> {
        val from = text.lastIndexOf('\n', (s - 1).coerceAtLeast(-1)).let { if (s == 0) 0 else it + 1 }
        // a selection that ends right after a newline does not include the next line
        val endAt = if (e > s && text.getOrNull(e - 1) == '\n') e - 1 else e
        val to = text.indexOf('\n', endAt).let { if (it < 0) text.length else it }
        return from to to
    }

    private fun mapLines(text: String, a: Int, b: Int, f: (List<String>) -> List<String>): MdEditResult {
        val (s, e) = clamp(text, a, b)
        val (from, to) = lineRange(text, s, e)
        val lines = text.substring(from, to).split("\n")
        val mapped = f(lines)
        val joined = mapped.joinToString("\n")
        val out = text.replaceRange(from, to, joined)
        val delta = joined.length - (to - from)
        return if (s == e) {
            // a caret in a single line stays after the prefix change
            val firstDelta = mapped.first().length - lines.first().length
            MdEditResult(out, (s + firstDelta).coerceIn(from, from + joined.length))
        } else MdEditResult(out, from, to + delta)
    }

    /** `- `, `> ` or `- [ ] ` on every selected line; when they all have it already, removes it. */
    fun togglePrefix(text: String, a: Int, b: Int, kind: LinePrefix): MdEditResult = mapLines(text, a, b) { lines ->
        val body = lines.filter { it.isNotBlank() }
        val allHave = body.isNotEmpty() && body.all { kind.has(it) }
        lines.map { l ->
            when {
                l.isBlank() && lines.size > 1 -> l
                allHave -> kind.strip(l)
                else -> kind.add(kind.strip(l))
            }
        }
    }

    enum class LinePrefix(val marker: String) {
        Bullet("- "), Checklist("- [ ] "), Quote("> "), Numbered("1. ");

        fun has(l: String): Boolean = when (this) {
            Bullet -> BULLET.find(l)?.let { it.groupValues[3].isEmpty() } == true
            Checklist -> BULLET.find(l)?.let { it.groupValues[3].isNotEmpty() } == true
            Quote -> QUOTE.containsMatchIn(l)
            Numbered -> NUMBER.containsMatchIn(l)
        }

        fun strip(l: String): String {
            val m = BULLET.find(l) ?: NUMBER.find(l) ?: QUOTE.find(l) ?: return l
            return m.groupValues[1] + l.substring(m.value.length)
        }

        fun add(l: String): String {
            val indent = l.takeWhile { it == ' ' || it == '\t' }
            return indent + marker + l.substring(indent.length)
        }
    }

    /** `#`…`###`: the line gets that level; the same level again removes it. */
    fun heading(text: String, a: Int, b: Int, level: Int): MdEditResult = mapLines(text, a, b) { lines ->
        lines.map { l ->
            val m = HEADING.find(l)
            val bare = if (m != null) l.substring(m.value.length) else l
            if (m != null && m.groupValues[1].length == level) bare else "#".repeat(level) + " " + bare
        }
    }

    /** A fenced block around the selection (or an empty one with the caret inside). */
    fun codeBlock(text: String, a: Int, b: Int, lang: String = ""): MdEditResult {
        val (s, e) = clamp(text, a, b)
        val sel = text.substring(s, e)
        val before = if (s == 0 || text[s - 1] == '\n') "" else "\n"
        val after = if (e >= text.length || text[e] == '\n') "" else "\n"
        val open = "$before```$lang\n"
        val out = text.replaceRange(s, e, open + sel + (if (sel.isEmpty()) "" else "\n") + "```" + after)
        val caret = s + open.length
        return if (sel.isEmpty()) MdEditResult(out, caret) else MdEditResult(out, caret, caret + sel.length)
    }

    // ── keyboard ─────────────────────────────────────────────────────────────

    /**
     * Enter was just typed: [text] already holds the newline and [caret] stands after it. Continues a list, a checklist, a
     * numbered list or a quote on the new line; Enter on an item with no text removes the marker (ends the list).
     * Null when nothing special applies (the plain newline stays).
     */
    fun onNewline(text: String, caret: Int): MdEditResult? {
        if (caret < 1 || caret > text.length || text[caret - 1] != '\n') return null
        val lineStart = text.lastIndexOf('\n', caret - 2).let { it + 1 }
        val prev = text.substring(lineStart, caret - 1)
        BULLET.find(prev)?.let { m ->
            val rest = prev.substring(m.value.length)
            val task = m.groupValues[3].isNotEmpty()
            if (rest.isBlank()) return remove(text, lineStart, caret)
            val marker = m.groupValues[1] + m.groupValues[2] + " " + (if (task) "[ ] " else "")
            return insertAt(text, caret, marker)
        }
        NUMBER.find(prev)?.let { m ->
            val rest = prev.substring(m.value.length)
            if (rest.isBlank()) return remove(text, lineStart, caret)
            val next = m.groupValues[2].toLong() + 1
            return insertAt(text, caret, m.groupValues[1] + next + m.groupValues[3] + " ")
        }
        QUOTE.find(prev)?.let { m ->
            if (prev.substring(m.value.length).isBlank()) return remove(text, lineStart, caret)
            return insertAt(text, caret, m.groupValues[1] + "> ")
        }
        // keep the indentation of an indented paragraph line
        val indent = prev.takeWhile { it == ' ' || it == '\t' }
        if (indent.isNotEmpty() && prev.isNotBlank()) return insertAt(text, caret, indent)
        return null
    }

    private fun insertAt(text: String, at: Int, s: String) = MdEditResult(text.substring(0, at) + s + text.substring(at), at + s.length)

    /** Empties the marker line [lineStart] up to [caret] (the newline included): the list ends, the caret is on a blank line. */
    private fun remove(text: String, lineStart: Int, caret: Int): MdEditResult =
        MdEditResult(text.substring(0, lineStart) + text.substring(caret - 1), lineStart)

    /** Two spaces more (or fewer) on every selected line; the caret/selection keeps its place on the text. */
    fun indent(text: String, a: Int, b: Int, outdent: Boolean = false, unit: String = "  "): MdEditResult {
        val (s, e) = clamp(text, a, b)
        val (from, to) = lineRange(text, s, e)
        val lines = text.substring(from, to).split("\n")
        var firstDelta = 0
        var total = 0
        val mapped = lines.mapIndexed { idx, l ->
            val n = if (outdent) {
                when {
                    l.startsWith(unit) -> unit.length
                    l.startsWith("\t") -> 1
                    l.startsWith(" ") -> 1
                    else -> 0
                }
            } else 0
            val out = if (outdent) l.substring(n) else if (l.isBlank()) l else unit + l
            val d = out.length - l.length
            if (idx == 0) firstDelta = d
            total += d
            out
        }
        val joined = mapped.joinToString("\n")
        val out = text.replaceRange(from, to, joined)
        return if (s == e) MdEditResult(out, (s + firstDelta).coerceAtLeast(from)) else MdEditResult(out, (s + firstDelta).coerceAtLeast(from), e + total)
    }

    /** The next heading level in the cycle none → # → ## → ### → none, for the single toolbar button. */
    fun nextHeadingLevel(text: String, caret: Int): Int {
        val ls = text.lastIndexOf('\n', (caret - 1).coerceAtLeast(-1)).let { if (caret <= 0) 0 else it + 1 }
        val le = text.indexOf('\n', ls).let { if (it < 0) text.length else it }
        val m = HEADING.find(text.substring(ls, le)) ?: return 1
        return if (m.groupValues[1].length >= 3) m.groupValues[1].length else m.groupValues[1].length + 1
    }

    // ── pictures (mirror of `assetRef`, `insertImage`, `altFromName` in js/wiki/md-edit.js) ──────────────

    /** The page-relative address of an uploaded picture: `../` for every folder the page sits in, then `_assets/<path>`, each segment encoded. */
    fun assetRef(pagePath: String, assetPath: String): String {
        val depth = pagePath.split('/').filter { it.isNotEmpty() }.size - 1
        val enc = assetPath.split('/').joinToString("/") { percent(it) }
        return "../".repeat(maxOf(0, depth)) + "_assets/" + enc
    }

    private fun percent(seg: String): String {
        val ok = { c: Char -> c.isLetterOrDigit() && c.code < 128 || c in "-_.!~*'()" }
        val sb = StringBuilder()
        for (b in seg.encodeToByteArray()) {
            val ch = (b.toInt() and 0xFF).toChar()
            if (b >= 0 && ok(ch)) sb.append(ch) else sb.append('%').append((b.toInt() and 0xFF).toString(16).uppercase().padStart(2, '0'))
        }
        return sb.toString()
    }

    /** `![alt](ref)` on a line of its own at the selection; brackets and line breaks leave the alt. The caret lands after it. */
    fun insertImage(text: String, a: Int, b: Int, alt: String, ref: String): MdEditResult {
        val (s, e) = clamp(text, a, b)
        val md = "![" + alt.replace(Regex("[\\[\\]\\n\\r]+"), " ").replace(Regex("\\s+"), " ").trim() + "](" + ref + ")"
        val lead = if (s > 0 && text[s - 1] != '\n') "\n\n" else ""
        val tail = if (e < text.length && text[e] != '\n') "\n\n" else "\n"
        return MdEditResult(text.substring(0, s) + lead + md + tail + text.substring(e), s + lead.length + md.length + tail.length)
    }

    /** A readable alt text from a file name: `IMG_2041-final.png` becomes `IMG 2041 final`. */
    fun altFromName(name: String): String =
        name.replace(Regex("\\.[A-Za-z0-9]{2,5}$"), "").replace(Regex("[_\\-.]+"), " ").replace(Regex("\\s+"), " ").trim().take(120)
}
