// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.text

/**
 * A numbered list a model wrote on ONE line («1. A — x 2. B — y 3. C») as separate lines, so it renders as the list it is
 * (SPEC §312.5). A 1:1 port of the web's `splitRunOnList`: at least three markers, consecutive from 1, each preceded by a
 * space (or the line start) and followed by a space; lines with code spans, tables or links are left alone.
 */
object RunOnList {
    /** The line as lines (an optional lead-in, a blank line, then one per item), or null when it is not such a list. */
    fun split(line: String): List<String>? {
        val s = line
        if (s.length < 12 || s.any { it == '`' || it == '|' } || s.contains("](")) return null
        val marks = ArrayList<IntArray>() // start, length
        var from = 0
        for (want in 1..99) {
            val token = "$want."
            var found = -1
            var end = 0
            var p = from
            while (true) {
                val idx = s.indexOf(token, p)
                if (idx < 0) break
                p = idx + 1
                if (idx != 0 && !s[idx - 1].isWhitespace()) continue
                var q = idx + token.length
                val wsStart = q
                while (q < s.length && s[q].isWhitespace()) q++
                if (q == wsStart || q >= s.length) continue // needs a space, then something
                found = idx; end = q
                break
            }
            if (found < 0) break
            marks += intArrayOf(found, token.length)
            from = end
        }
        if (marks.size < 3) return null
        val out = ArrayList<String>()
        val lead = s.substring(0, marks[0][0]).trim()
        if (lead.isNotEmpty()) { out += lead; out += "" }
        marks.forEachIndexed { i, m ->
            val to = if (i + 1 < marks.size) marks[i + 1][0] else s.length
            out += s.substring(m[0], to).trim()
        }
        return out
    }

    /** [md] with every run-on list line outside a fenced block split; unchanged when there is none. */
    fun repair(md: String): String {
        if (!md.contains("1.")) return md
        var fenced = false
        var changed = false
        val out = ArrayList<String>()
        for (line in md.split("\n")) {
            if (line.trimStart().startsWith("```")) { fenced = !fenced; out += line; continue }
            val parts = if (fenced) null else split(line)
            if (parts == null) out += line else { out += parts; changed = true }
        }
        return if (changed) out.joinToString("\n") else md
    }
}
