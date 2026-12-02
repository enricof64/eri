// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.text

/** Blocchi del markdown che sappiamo mostrare: abbastanza per le pagine della wiki. */
sealed interface MdBlock {
    data class Heading(val level: Int, val text: String) : MdBlock
    data class Para(val text: String) : MdBlock
    /** [checked]: a task item (`- [ ]` is false, `- [x]` is true); null for a plain item. */
    data class Bullet(val text: String, val ordered: String? = null, val depth: Int = 0, val checked: Boolean? = null) : MdBlock
    data class Quote(val text: String) : MdBlock
    /** A fenced block; [lang] is the info string after the fence (```kotlin), if any. */
    data class Code(val text: String, val lang: String? = null) : MdBlock
    /** Only with `tables = true`: header cells and body rows (cells already trimmed). */
    data class Table(val header: List<String>, val rows: List<List<String>>) : MdBlock
    data object Rule : MdBlock
    /** `> [!note] Title` and the quoted lines under it ([body] is Markdown); [kind] is lower case (note, tip, warning, danger, info…). */
    data class Callout(val kind: String, val title: String, val body: String) : MdBlock
    /** A paragraph that is only an image: `![alt](url)`. */
    data class Image(val alt: String, val url: String) : MdBlock
    /** The `[^1]: text` definitions of the page, gathered at its end. */
    data class Footnotes(val items: List<Pair<String, String>>) : MdBlock
}

/**
 * Markdown of a wiki page or a note: [parseChatMarkdown] with the page's own conventions, a newline that stays a newline (the
 * owner types lines, not paragraphs) and the YAML front matter hidden.
 */
fun parseWikiMarkdown(md: String): List<MdBlock> = liftImages(parseMarkdown(md, tables = true, keepLineBreaks = true))

private val INLINE_IMAGE = Regex("""!\[([^\]]*)]\(([^)\n]+)\)""")

/**
 * A picture written inside a sentence or a list item (`Step 1 ![](assets/a.png) then...`, or an image line glued to its caption)
 * is lifted out into an image block of its own: the reader draws pictures as blocks, and an inline image would show only its alt text.
 * The text around it keeps its place (a list item keeps its marker and the words before the picture).
 */
internal fun liftImages(blocks: List<MdBlock>): List<MdBlock> {
    val out = ArrayList<MdBlock>(blocks.size)
    for (b in blocks) {
        val text = when (b) { is MdBlock.Para -> b.text; is MdBlock.Bullet -> b.text; else -> null }
        val found = text?.let { INLINE_IMAGE.findAll(it).toList() }.orEmpty()
        if (text == null || found.isEmpty()) { out += b; continue }
        val images = found.map { MdBlock.Image(it.groupValues[1], it.groupValues[2].trim()) }
        val rest = INLINE_IMAGE.replace(text, "").lines().joinToString("\n") { it.trim() }.trim()
        when (b) {
            is MdBlock.Para -> {
                var at = 0
                for ((k, m) in found.withIndex()) {
                    text.substring(at, m.range.first).trim().takeIf { it.isNotEmpty() }?.let { out += MdBlock.Para(it) }
                    out += images[k]; at = m.range.last + 1
                }
                text.substring(at).trim().takeIf { it.isNotEmpty() }?.let { out += MdBlock.Para(it) }
            }
            is MdBlock.Bullet -> { out += b.copy(text = rest.ifEmpty { images.first().alt.ifBlank { " " } }); out += images }
            else -> out += b
        }
    }
    return out
}

private val FRONT_KEY = Regex("""^[\w.-]+\s*:.*|^\s+-\s.*|^\s+\S.*|^-\s.*""")

/** [md] without its leading `---`…`---` front matter (only when every line inside looks like YAML); otherwise unchanged. */
fun stripFrontMatter(md: String): String {
    val text = md.trimStart('\uFEFF')
    if (!text.startsWith("---")) return md
    val lines = text.replace("\r", "").lines()
    if (lines[0].trim() != "---") return md
    val end = (1 until minOf(lines.size, 80)).firstOrNull { lines[it].trim() == "---" || lines[it].trim() == "..." } ?: return md
    val inside = lines.subList(1, end).filter { it.isNotBlank() }
    if (inside.isEmpty() || !inside.all { FRONT_KEY.matches(it) }) return md
    return lines.drop(end + 1).joinToString("\n").trimStart('\n')
}

/**
 * Markdown of a chat answer: real tables and line breaks kept inside a
 * paragraph (a model writes "line\nline" meaning two lines). A numbered list written on one line («1. A 2. B 3. C»,
 * SPEC §312.5) is split into the list it is.
 */
fun parseChatMarkdown(md: String): List<MdBlock> = parseMarkdown(RunOnList.repair(md), tables = true, keepLineBreaks = true)

/** Cells of a table row: `| a | b |` → [a, b] (outer pipes optional, `\|` kept as a pipe). */
internal fun tableCells(row: String): List<String> {
    var r = row.trim()
    if (r.startsWith("|")) r = r.drop(1)
    if (r.endsWith("|") && !r.endsWith("\\|")) r = r.dropLast(1)
    val cells = mutableListOf<String>()
    val cur = StringBuilder()
    var i = 0
    while (i < r.length) {
        val c = r[i]
        if (c == '\\' && i + 1 < r.length && r[i + 1] == '|') { cur.append('|'); i += 2; continue }
        if (c == '|') { cells += cur.toString().trim(); cur.clear() } else cur.append(c)
        i++
    }
    cells += cur.toString().trim()
    return cells
}

/**
 * Parser a righe, tollerante: ciò che non riconosce diventa paragrafo.
 * [tables]: `| a | b |` blocks become [MdBlock.Table] (otherwise monospaced code,
 * as the wiki shows them). [keepLineBreaks]: a single newline inside a paragraph
 * stays a newline instead of a space.
 */
fun parseMarkdown(md: String, tables: Boolean = false, keepLineBreaks: Boolean = false): List<MdBlock> {
    val out = mutableListOf<MdBlock>()
    val footnotes = mutableListOf<Pair<String, String>>()
    val para = StringBuilder()
    fun flush() {
        if (para.isBlank()) { para.clear(); return }
        val text = para.toString().trim()
        para.clear()
        val img = STANDALONE_IMAGE.matchEntire(text)
        out += if (img != null) MdBlock.Image(img.groupValues[1], img.groupValues[2].trim()) else MdBlock.Para(text)
    }
    val lines = stripFrontMatter(md).replace("\r", "").lines()
    // indentation of the open list items: a deeper item is a deeper level, whatever the width of the step (2, 3, 4, tab)
    val indents = mutableListOf<Int>()
    fun levelOf(width: Int): Int {
        while (indents.isNotEmpty() && indents.last() > width) indents.removeAt(indents.lastIndex)
        if (indents.isEmpty() || indents.last() < width) indents += width
        return indents.lastIndex
    }
    var i = 0
    while (i < lines.size) {
        val raw = lines[i]
        val l = raw.trimEnd()
        val t = l.trimStart()
        val width = l.takeWhile { it == ' ' || it == '\t' }.sumOf { if (it == '\t') 4 else 1 }
        val fence = FENCE_OPEN.find(t)
        when {
            fence != null -> {
                flush(); indents.clear()
                val mark = fence.groupValues[1]
                val lang = fence.groupValues[2].trim().split(Regex("\\s+")).firstOrNull()?.takeIf { it.isNotEmpty() }
                val code = StringBuilder()
                i++
                while (i < lines.size && !(lines[i].trimStart().startsWith(mark) && lines[i].trim().all { it == mark[0] })) { code.appendLine(lines[i]); i++ }
                out += MdBlock.Code(code.toString().trimEnd(), lang)
            }
            t.isEmpty() -> { flush(); indents.clear() }
            t.startsWith("|") -> {
                // tabella: si mostra com'e', in monospazio e scorrevole (righe di separazione tolte)
                flush(); indents.clear()
                val rows = StringBuilder()
                while (i < lines.size && lines[i].trimStart().startsWith("|")) {
                    val r = lines[i].trim()
                    if (!Regex("^\\|[\\s:|-]+\\|$").matches(r)) rows.appendLine(r)
                    i++
                }
                i--
                if (tables) {
                    val parsed = rows.toString().trimEnd().lines().filter { it.isNotBlank() }.map { tableCells(it) }
                    if (parsed.isNotEmpty()) {
                        val width2 = parsed.maxOf { it.size }
                        val norm = parsed.map { r -> r + List(width2 - r.size) { "" } }
                        out += MdBlock.Table(norm.first(), norm.drop(1))
                    }
                } else {
                    out += MdBlock.Code(rows.toString().trimEnd())
                }
            }
            Regex("^#{1,6} ").containsMatchIn(t) -> { flush(); indents.clear(); val lv = t.takeWhile { it == '#' }.length; out += MdBlock.Heading(lv, t.drop(lv).trim().replace(CLOSING_HASHES, "")) }
            RULE.matches(t) -> { flush(); indents.clear(); out += MdBlock.Rule }
            FOOTNOTE_DEF.matches(t) -> { flush(); val m = FOOTNOTE_DEF.matchEntire(t)!!; footnotes += m.groupValues[1] to m.groupValues[2].trim() }
            BULLET.containsMatchIn(t) -> {
                flush()
                var body = t.drop(2).trim()
                var checked: Boolean? = null
                TASK.matchEntire(body)?.let { checked = it.groupValues[1] != " "; body = it.groupValues[2] }
                out += MdBlock.Bullet(body, depth = levelOf(width), checked = checked)
            }
            NUMBERED.containsMatchIn(t) -> { flush(); val n = t.takeWhile { it.isDigit() }; out += MdBlock.Bullet(t.drop(n.length + 1).trim(), "$n.", levelOf(width)) }
            t.startsWith(">") -> {
                flush(); indents.clear()
                val quoted = mutableListOf<String>()
                while (i < lines.size && lines[i].trimStart().startsWith(">")) { quoted += lines[i].trimStart().removePrefix(">").removePrefix(" ").trimEnd(); i++ }
                i--
                val call = quoted.firstOrNull()?.let { CALLOUT.matchEntire(it.trim()) }
                out += if (call != null) {
                    MdBlock.Callout(call.groupValues[1].lowercase(), call.groupValues[2].trim(), quoted.drop(1).joinToString("\n").trim())
                } else MdBlock.Quote(quoted.joinToString(if (keepLineBreaks) "\n" else " ") { it.trim() }.trim())
            }
            t.startsWith("{:") && t.endsWith("}") -> Unit          // attributi di blocco di SiYuan (kramdown IAL)
            // an indented line right under a list item continues it (a wrapped sentence, a second line of the item)
            width > 0 && para.isEmpty() && out.lastOrNull() is MdBlock.Bullet && !t.startsWith("<") -> {
                val last = out.removeAt(out.lastIndex) as MdBlock.Bullet
                out += last.copy(text = last.text + (if (keepLineBreaks) "\n" else " ") + t)
            }
            else -> { indents.clear(); if (para.isNotEmpty()) para.append(if (keepLineBreaks) '\n' else ' '); para.append(t) }
        }
        i++
    }
    flush()
    if (footnotes.isNotEmpty()) out += MdBlock.Footnotes(footnotes)
    return out
}

private val FENCE_OPEN = Regex("""^(`{3,}|~{3,})(.*)$""")
private val RULE = Regex("""^([-*_])(\s*\1){2,}$""")
private val BULLET = Regex("^[-*+] ")
private val NUMBERED = Regex("^\\d+[.)] ")
private val TASK = Regex("""^\[([ xX])]\s+(.*)$""")
private val CALLOUT = Regex("""^\[!([A-Za-z][\w-]*)][+-]?\s*(.*)$""")
private val FOOTNOTE_DEF = Regex("""^\[\^([^\]\s]+)]:\s*(.*)$""")
private val STANDALONE_IMAGE = Regex("""^!\[([^\]]*)]\(([^)\n]+)\)$""")
private val CLOSING_HASHES = Regex("""\s+#+$""")
