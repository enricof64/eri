// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.notes.ui

/**
 * The editor's view of a note's Markdown (redesign v1): a title (the first
 * line, as Nextcloud Notes makes it) and a body cut into blocks — text,
 * checklist items, images — each edited on its own. Pure: every edit returns
 * the new body text and where the cursor goes, so the text the server gets is
 * always plain Markdown (`- [ ] item`, `![](.attachments.1/x.png)`).
 */
object NoteDoc {
    // ── title / body ────────────────────────────────────────────────────────

    /** [content] = [prefix] + [title] + [sep] + [body]; [prefix] is a Markdown heading mark («# »). */
    data class Parts(val prefix: String, val title: String, val sep: String, val body: String)

    private val heading = Regex("""^(#{1,6}\s+)""")
    private val sepRe = Regex("""^\n+""")

    fun split(content: String): Parts {
        val nl = content.indexOf('\n')
        val first = if (nl < 0) content else content.substring(0, nl)
        val prefix = heading.find(first)?.value.orEmpty()
        val rest = if (nl < 0) "" else content.substring(nl)
        val sep = sepRe.find(rest)?.value.orEmpty()
        return Parts(prefix, first.substring(prefix.length), sep, rest.substring(sep.length))
    }

    fun join(p: Parts): String {
        val head = if (p.title.isEmpty()) "" else p.prefix + p.title
        if (p.body.isEmpty()) return head
        return head + p.sep.ifEmpty { "\n" } + p.body
    }

    /** New title (one line: a pasted newline moves the rest into the body). Returns (content, text moved to the body). */
    fun withTitle(content: String, title: String): Pair<String, String?> {
        val p = split(content)
        val nl = title.indexOf('\n')
        if (nl < 0) return join(p.copy(title = title)) to null
        val moved = title.substring(nl + 1)
        val body = if (p.body.isEmpty()) moved else moved + "\n" + p.body
        return join(p.copy(title = title.substring(0, nl), body = body)) to moved
    }

    fun withBody(content: String, body: String): String = join(split(content).copy(body = body))

    // ── blocks ──────────────────────────────────────────────────────────────

    sealed interface Block {
        /** First line of the block in the body. */
        val start: Int
        val lineCount: Int
        /** What the block's field shows. */
        val text: String
    }

    data class Text(override val start: Int, override val text: String) : Block {
        override val lineCount: Int get() = text.count { it == '\n' } + 1
    }

    /** `- [ ] text`: [lead] is everything before the text (indent, bullet, box, space). */
    data class Check(override val start: Int, val lead: String, val checked: Boolean, override val text: String, val depth: Int) : Block {
        override val lineCount: Int get() = 1
    }

    /** A line that is only an image: `![alt](path)`. */
    data class Image(override val start: Int, val alt: String, val path: String) : Block {
        override val lineCount: Int get() = 1
        override val text: String get() = ""
    }

    private val checkRe = Regex("""^(\s*[-*+]\s+\[([ xX])]\s?)(.*)$""")
    private val imageRe = Regex("""^\s*!\[([^\]]*)]\(\s*<?([^)\s>]+)>?(?:\s+"[^"]*")?\s*\)\s*$""")
    private val bulletRe = Regex("""^(\s*)([-*+])\s+(.*)$""")

    fun lines(body: String): List<String> = body.split('\n')

    fun blocks(body: String): List<Block> {
        val ls = lines(body)
        val out = ArrayList<Block>()
        val buf = ArrayList<String>()
        var bufStart = 0
        fun flush() {
            if (buf.isNotEmpty()) out += Text(bufStart, buf.joinToString("\n"))
            buf.clear()
        }
        ls.forEachIndexed { i, line ->
            val c = checkRe.matchEntire(line)
            val img = if (c == null) imageRe.matchEntire(line) else null
            when {
                c != null -> {
                    flush()
                    val lead = c.groupValues[1]
                    out += Check(i, lead, c.groupValues[2] != " ", c.groupValues[3],
                        lead.takeWhile { it == ' ' || it == '\t' }.replace("\t", "  ").length / 2)
                }
                img != null -> {
                    flush()
                    out += Image(i, img.groupValues[1], img.groupValues[2])
                }
                else -> {
                    if (buf.isEmpty()) bufStart = i
                    buf += line
                }
            }
        }
        flush()
        if (out.isEmpty()) out += Text(0, "")
        return out
    }

    // ── edits ───────────────────────────────────────────────────────────────

    /** A cursor in the body: line and column (characters from the line start). */
    data class Cursor(val line: Int, val col: Int)

    data class Edit(val body: String, val cursor: Cursor)

    private fun replaceLines(body: String, from: Int, count: Int, with: List<String>): String {
        val ls = lines(body).toMutableList()
        val end = (from + count).coerceAtMost(ls.size)
        for (k in from until end) ls.removeAt(from)
        ls.addAll(from.coerceAtMost(ls.size), with)
        return ls.joinToString("\n")
    }

    /** Line [line] of [body] replaced by [with]. */
    fun replaceLine(body: String, line: Int, with: String): String = replaceLines(body, line, 1, listOf(with))

    /** The text field of [block] now shows [text] with the cursor at [sel]. */
    fun editText(body: String, block: Text, text: String, sel: Int): Edit {
        val s = sel.coerceIn(0, text.length)
        val before = text.substring(0, s)
        val line = block.start + before.count { it == '\n' }
        val col = s - (before.lastIndexOf('\n') + 1)
        return Edit(replaceLines(body, block.start, block.lineCount, text.split('\n')), Cursor(line, col))
    }

    /**
     * The field of checklist item [block] now shows [text]. A newline (Enter)
     * makes a new unchecked item below with what follows the cursor; Enter on an
     * empty item ends the list (the line becomes plain text).
     */
    fun editCheck(body: String, block: Check, text: String, sel: Int): Edit {
        val nl = text.indexOf('\n')
        if (nl < 0) {
            return Edit(replaceLines(body, block.start, 1, listOf(block.lead + text)),
                Cursor(block.start, block.lead.length + sel.coerceIn(0, text.length)))
        }
        val before = text.substring(0, nl)
        val after = text.substring(nl + 1)
        if (before.isEmpty() && after.isEmpty() && block.text.isEmpty()) {
            return Edit(replaceLines(body, block.start, 1, listOf("")), Cursor(block.start, 0))
        }
        val newLead = uncheckedLead(block.lead)
        return Edit(replaceLines(body, block.start, 1, listOf(block.lead + before, newLead + after)),
            Cursor(block.start + 1, newLead.length))
    }

    private fun uncheckedLead(lead: String) = lead.replace(Regex("""\[[xX]]"""), "[ ]")

    /** The box of item [block] flipped. */
    fun toggleCheck(body: String, block: Check): String {
        val lead = if (block.checked) uncheckedLead(block.lead) else block.lead.replaceFirst("[ ]", "[x]")
        return replaceLines(body, block.start, 1, listOf(lead + block.text))
    }

    /**
     * Backspace with the cursor at the start of [block]: an item becomes plain
     * text (its box goes); a text block joins the line above when that is an
     * item or text. Null = nothing to do.
     */
    fun backspaceAtStart(body: String, block: Block): Edit? {
        val ls = lines(body)
        return when (block) {
            is Check -> Edit(replaceLines(body, block.start, 1, listOf(block.text)), Cursor(block.start, 0))
            is Text -> {
                if (block.start == 0) return null
                val prev = ls[block.start - 1]
                if (imageRe.matchEntire(prev) != null) return null
                val joined = prev + ls[block.start]
                Edit(replaceLines(body, block.start - 1, 2, listOf(joined)), Cursor(block.start - 1, prev.length))
            }
            is Image -> null
        }
    }

    /** Removes line [line] (an image the user took out). */
    fun removeLine(body: String, line: Int): String = replaceLines(body, line, 1, emptyList())

    /** The format pill's «bullet list»: item → bullet, bullet → plain, plain → bullet. */
    fun toggleBullet(body: String, cursor: Cursor): Edit = rewriteLine(body, cursor) { l ->
        val c = checkRe.matchEntire(l)
        val b = bulletRe.matchEntire(l)
        when {
            c != null -> c.groupValues[1].takeWhile { it == ' ' || it == '\t' } + "- " + c.groupValues[3]
            b != null -> b.groupValues[1] + b.groupValues[3]
            else -> "- $l"
        }
    }

    /** The format pill's «checkbox»: item → plain, bullet → item, plain → item. */
    fun toggleChecklist(body: String, cursor: Cursor): Edit = rewriteLine(body, cursor) { l ->
        val c = checkRe.matchEntire(l)
        val b = bulletRe.matchEntire(l)
        when {
            c != null -> c.groupValues[1].takeWhile { it == ' ' || it == '\t' } + c.groupValues[3]
            b != null -> b.groupValues[1] + b.groupValues[2] + " [ ] " + b.groupValues[3]
            else -> "- [ ] $l"
        }
    }

    private fun rewriteLine(body: String, cursor: Cursor, f: (String) -> String): Edit {
        val ls = lines(body)
        val line = cursor.line.coerceIn(0, ls.size - 1)
        val old = ls[line]
        val new = f(old)
        val col = (cursor.col + new.length - old.length).coerceIn(0, new.length)
        return Edit(replaceLines(body, line, 1, listOf(new)), Cursor(line, col))
    }

    /** [lines] inserted after the line of [cursor] (an image, a dictation); the cursor goes after them. */
    fun insertLinesAfter(body: String, cursor: Cursor?, insert: List<String>): Edit {
        val ls = lines(body)
        if (body.isEmpty()) return Edit(insert.joinToString("\n"), Cursor(insert.size - 1, insert.last().length))
        val at = ((cursor?.line ?: (ls.size - 1)) + 1).coerceIn(0, ls.size)
        val out = ls.toMutableList().apply { addAll(at, insert) }
        return Edit(out.joinToString("\n"), Cursor(at + insert.size - 1, insert.last().length))
    }

    /** Ticket #47: a ```-fenced code block after the line of [cursor]; the cursor goes to its empty line. */
    fun insertCodeBlock(body: String, cursor: Cursor?): Edit {
        val fence = listOf("```", "", "```")
        val ls = lines(body)
        if (body.isEmpty()) return Edit(fence.joinToString("\n"), Cursor(1, 0))
        val at = ((cursor?.line ?: (ls.size - 1)) + 1).coerceIn(0, ls.size)
        val out = ls.toMutableList().apply { addAll(at, fence) }
        return Edit(out.joinToString("\n"), Cursor(at + 1, 0))
    }

    /** «**bold**» around [start]..[end] of [text]; with no selection the marks go around the cursor. Returns (text, selStart, selEnd). */
    fun bold(text: String, start: Int, end: Int): Triple<String, Int, Int> {
        val a = minOf(start, end).coerceIn(0, text.length)
        val b = maxOf(start, end).coerceIn(0, text.length)
        // already bold: take the marks away
        if (a >= 2 && b + 2 <= text.length && text.substring(a - 2, a) == "**" && text.substring(b, b + 2) == "**") {
            return Triple(text.removeRange(b, b + 2).removeRange(a - 2, a), a - 2, b - 2)
        }
        return Triple(text.substring(0, a) + "**" + text.substring(a, b) + "**" + text.substring(b), a + 2, b + 2)
    }

    /** Ticket #47: «`code`» around [start]..[end] of [text], the same convention as [bold]. */
    fun code(text: String, start: Int, end: Int): Triple<String, Int, Int> {
        val a = minOf(start, end).coerceIn(0, text.length)
        val b = maxOf(start, end).coerceIn(0, text.length)
        // already inline code: take the marks away
        if (a >= 1 && b + 1 <= text.length && text[a - 1] == '`' && text[b] == '`') {
            return Triple(text.removeRange(b, b + 1).removeRange(a - 1, a), a - 1, b - 1)
        }
        return Triple(text.substring(0, a) + "`" + text.substring(a, b) + "`" + text.substring(b), a + 1, b + 1)
    }

    private val headingLineRe = Regex("""^(#{1,6})\s+""")

    /**
     * Ticket #47: the format pill's heading levels (1-3) and «Normale» (0) for
     * the cursor's line. Tapping the level already there reverts to plain text
     * (the same toggle feel as [toggleBullet] / [toggleChecklist]).
     */
    fun toggleHeading(body: String, cursor: Cursor, level: Int): Edit = rewriteLine(body, cursor) { l ->
        val m = headingLineRe.find(l)
        val currentLevel = m?.value?.trim()?.length ?: 0
        val stripped = if (m != null) l.substring(m.value.length) else l
        if (level <= 0 || currentLevel == level) stripped else "#".repeat(level) + " " + stripped
    }

    /** Where [cursor] lands among [blocks]: (block index, offset in its field). Images are skipped for the next field. */
    fun locate(blocks: List<Block>, cursor: Cursor): Pair<Int, Int> {
        val i = blocks.indexOfFirst { cursor.line >= it.start && cursor.line < it.start + it.lineCount }
        if (i < 0) {
            val last = blocks.indexOfLast { it !is Image }.coerceAtLeast(0)
            return last to blocks[last].text.length
        }
        return when (val b = blocks[i]) {
            is Text -> {
                val ls = b.text.split('\n')
                var off = 0
                for (k in 0 until cursor.line - b.start) off += ls[k].length + 1
                i to (off + cursor.col.coerceIn(0, ls[cursor.line - b.start].length))
            }
            is Check -> i to (cursor.col - b.lead.length).coerceIn(0, b.text.length)
            is Image -> {
                val next = (i + 1 until blocks.size).firstOrNull { blocks[it] !is Image }
                    ?: (i - 1 downTo 0).firstOrNull { blocks[it] !is Image }
                    ?: return i to 0
                next to if (next > i) 0 else blocks[next].text.length
            }
        }
    }

    /** The body cursor of offset [offset] in the field of [block]. */
    fun cursorOf(block: Block, offset: Int): Cursor = when (block) {
        is Text -> {
            val before = block.text.substring(0, offset.coerceIn(0, block.text.length))
            Cursor(block.start + before.count { it == '\n' }, before.length - (before.lastIndexOf('\n') + 1))
        }
        is Check -> Cursor(block.start, block.lead.length + offset.coerceIn(0, block.text.length))
        is Image -> Cursor(block.start, 0)
    }
}
