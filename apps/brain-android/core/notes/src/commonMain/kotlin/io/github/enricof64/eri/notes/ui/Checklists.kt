// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.notes.ui

/**
 * Markdown checklists (`- [ ] item`, `- [x] done`), the syntax Nextcloud Notes
 * renders too. Pure: the preview splits a note into Markdown blocks and
 * checkbox lines, and a tap toggles the box in the text itself.
 */
object Checklists {
    private val item = Regex("""^(\s*)([-*+])\s+\[([ xX])]\s?(.*)$""")

    sealed interface Segment {
        data class Text(val markdown: String) : Segment
        data class Check(val line: Int, val checked: Boolean, val text: String, val depth: Int) : Segment
    }

    fun segments(content: String): List<Segment> {
        val out = ArrayList<Segment>()
        val buf = StringBuilder()
        fun flush() {
            if (buf.isNotBlank()) out += Segment.Text(buf.toString().trimEnd('\n'))
            buf.clear()
        }
        content.lines().forEachIndexed { i, line ->
            val m = item.matchEntire(line)
            if (m != null) {
                flush()
                val (indent, _, mark, text) = m.destructured
                out += Segment.Check(i, mark != " ", text, indent.replace("\t", "  ").length / 2)
            } else {
                buf.append(line).append('\n')
            }
        }
        flush()
        return out
    }

    /** [content] with the box on [line] flipped; unchanged if that line is not a checklist item. */
    fun toggle(content: String, line: Int): String {
        val lines = content.lines().toMutableList()
        if (line !in lines.indices) return content
        val m = item.matchEntire(lines[line]) ?: return content
        val (indent, bullet, mark, text) = m.destructured
        val next = if (mark == " ") "x" else " "
        lines[line] = "$indent$bullet [$next] $text".trimEnd()
        return lines.joinToString("\n")
    }

    /** Text after inserting a new empty item at [cursor] (on its own line). Returns (text, new cursor). */
    fun insertItem(content: String, cursor: Int): Pair<String, Int> {
        val at = cursor.coerceIn(0, content.length)
        val before = content.substring(0, at)
        val after = content.substring(at)
        val prefix = if (before.isEmpty() || before.endsWith("\n")) "" else "\n"
        val ins = "$prefix- [ ] "
        return (before + ins + after) to (at + ins.length)
    }

    /** "3/5" style progress, or null when the note has no checklist. */
    fun progress(content: String): Pair<Int, Int>? {
        var done = 0
        var total = 0
        for (l in content.lineSequence()) {
            val m = item.matchEntire(l) ?: continue
            total++
            if (m.groupValues[3] != " ") done++
        }
        return if (total == 0) null else done to total
    }
}
