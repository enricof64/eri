// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.text

/** Blocchi del markdown che sappiamo mostrare: abbastanza per le pagine della wiki. */
sealed interface MdBlock {
    data class Heading(val level: Int, val text: String) : MdBlock
    data class Para(val text: String) : MdBlock
    data class Bullet(val text: String, val ordered: String? = null, val depth: Int = 0) : MdBlock
    data class Quote(val text: String) : MdBlock
    /** A fenced block; [lang] is the info string after the fence (```kotlin), if any. */
    data class Code(val text: String, val lang: String? = null) : MdBlock
    /** Only with `tables = true`: header cells and body rows (cells already trimmed). */
    data class Table(val header: List<String>, val rows: List<List<String>>) : MdBlock
    data object Rule : MdBlock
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
    val para = StringBuilder()
    fun flush() { if (para.isNotBlank()) out += MdBlock.Para(para.toString().trim()); para.clear() }
    val lines = md.replace("\r", "").lines()
    var i = 0
    while (i < lines.size) {
        val raw = lines[i]
        val l = raw.trimEnd()
        val t = l.trimStart()
        when {
            t.startsWith("```") -> {
                flush()
                val lang = t.removePrefix("```").trim().takeIf { it.isNotEmpty() }
                val code = StringBuilder()
                i++
                while (i < lines.size && !lines[i].trimStart().startsWith("```")) { code.appendLine(lines[i]); i++ }
                out += MdBlock.Code(code.toString().trimEnd(), lang)
            }
            t.isEmpty() -> flush()
            t.startsWith("|") -> {
                // tabella: si mostra com'e', in monospazio e scorrevole (righe di separazione tolte)
                flush()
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
                        val width = parsed.maxOf { it.size }
                        val norm = parsed.map { r -> r + List(width - r.size) { "" } }
                        out += MdBlock.Table(norm.first(), norm.drop(1))
                    }
                } else {
                    out += MdBlock.Code(rows.toString().trimEnd())
                }
            }
            Regex("^#{1,6} ").containsMatchIn(t) -> { flush(); val lv = t.takeWhile { it == '#' }.length; out += MdBlock.Heading(lv, t.drop(lv).trim()) }
            t == "---" || t == "***" -> { flush(); out += MdBlock.Rule }
            Regex("^[-*+] ").containsMatchIn(t) -> { flush(); out += MdBlock.Bullet(t.drop(2).trim(), depth = (l.length - t.length) / 2) }
            Regex("^\\d+[.)] ").containsMatchIn(t) -> { flush(); val n = t.takeWhile { it.isDigit() }; out += MdBlock.Bullet(t.drop(n.length + 1).trim(), "$n.", (l.length - t.length) / 2) }
            t.startsWith(">") -> { flush(); out += MdBlock.Quote(t.trimStart('>').trim()) }
            t.startsWith("{:") && t.endsWith("}") -> Unit          // attributi di blocco di SiYuan (kramdown IAL)
            else -> { if (para.isNotEmpty()) para.append(if (keepLineBreaks) '\n' else ' '); para.append(t) }
        }
        i++
    }
    flush()
    return out
}

