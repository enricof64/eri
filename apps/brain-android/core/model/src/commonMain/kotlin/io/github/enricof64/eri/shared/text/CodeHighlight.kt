// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.text

/** What a stretch of code is, for colouring. [Plain] stretches are not listed in the result of [CodeHighlight.tokens]. */
enum class CodeKind { Keyword, Str, Comment, Number, Type, Property, Tag, Heading, Operator }

data class CodeToken(val start: Int, val end: Int, val kind: CodeKind)

/**
 * A small tokenizer for the code blocks of wiki pages, notes and chat: comments, strings, numbers, keywords and types
 * for the languages people actually paste (kotlin, swift, js/ts, python, json, yaml, bash, sql, html/css, markdown).
 * Not a grammar: nothing is parsed or run, an unknown language yields no tokens, and it never throws.
 */
object CodeHighlight {
    private class Spec(
        val keywords: Set<String>,
        val lineComments: List<String> = listOf("//"),
        val block: Pair<String, String>? = "/*" to "*/",
        val quotes: String = "\"'",
        val backtick: Boolean = false,
        val triple: Boolean = false,
        val types: Boolean = true,
    )

    private fun kw(s: String) = s.split(' ').filter { it.isNotEmpty() }.toSet()

    private val C_LIKE = kw("abstract as break by class companion const constructor continue data do else enum extends false final finally for fun get if implements import in init inline inner interface internal is lateinit let new null object of open operator out override package private protected public return sealed set static super suspend switch this throw throws true try typealias val var vararg when where while")
    private val SWIFT = kw("actor associatedtype async await break case catch class continue default defer deinit do else enum extension fallthrough false fileprivate final for func guard if import in init inout internal is let nil open operator override private protocol public repeat rethrows return self Self some static struct subscript super switch throw throws true try typealias var weak where while")
    private val JS = kw("abstract as async await break case catch class const continue debugger declare default delete do else enum export extends false finally for from function get if implements import in instanceof interface let namespace new null of private protected public readonly return set static super switch this throw true try type typeof undefined var void while with yield")
    private val PY = kw("and as assert async await break class continue def del elif else except False finally for from global if import in is lambda None nonlocal not or pass raise return self True try while with yield")
    private val SH = kw("case do done echo elif else esac exit export fi for function if in local read return set shift source then unset until while")
    private val SQL = kw("add all alter and as asc between by case create database delete desc distinct drop else end exists from group having in index inner insert into is join key left like limit not null on or order outer primary references right select set table then union unique update values view when where with")
    private val CSS = kw("important")
    private val JSON = kw("true false null")
    private val YAML = kw("true false null yes no on off")

    private fun specOf(lang: String?): Spec? = when (lang?.trim()?.lowercase()) {
        "kotlin", "kt", "kts", "java", "scala", "groovy", "gradle" -> Spec(C_LIKE, backtick = false, triple = true)
        "swift" -> Spec(SWIFT, triple = true)
        "js", "javascript", "jsx", "mjs", "cjs", "ts", "typescript", "tsx", "node" -> Spec(JS, backtick = true)
        "py", "python", "python3" -> Spec(PY, lineComments = listOf("#"), block = null, triple = true)
        "sh", "bash", "shell", "zsh", "console", "shellscript", "dockerfile", "makefile", "make" -> Spec(SH, lineComments = listOf("#"), block = null, types = false)
        "sql", "postgres", "postgresql", "sqlite", "mysql" -> Spec(SQL, lineComments = listOf("--"), block = "/*" to "*/", types = false)
        "css", "scss", "less" -> Spec(CSS, lineComments = listOf("//"), types = false)
        "json", "jsonc", "json5" -> Spec(JSON, lineComments = listOf("//"), types = false)
        "yaml", "yml", "toml", "ini" -> Spec(YAML, lineComments = listOf("#"), block = null, types = false)
        "c", "cpp", "c++", "cs", "csharp", "go", "golang", "rust", "rs", "dart", "php" -> Spec(C_LIKE + kw("func fn struct impl let mut pub use mod match loop defer chan go select range"), backtick = lang.orEmpty().lowercase().startsWith("go"))
        else -> null
    }

    /** True when [lang] is one the tokenizer knows. */
    fun supports(lang: String?): Boolean = lang != null && (specOf(lang) != null || lang.lowercase() in MARKUP || lang.lowercase() in MD)

    private val MARKUP = setOf("html", "xml", "svg", "vue", "xhtml")
    private val MD = setOf("md", "markdown")

    fun tokens(code: String, lang: String?): List<CodeToken> {
        val l = lang?.trim()?.lowercase().orEmpty()
        return runCatching {
            when {
                l in MARKUP -> markup(code)
                l in MD -> markdown(code)
                else -> specOf(l)?.let { generic(code, it, l) } ?: emptyList()
            }
        }.getOrDefault(emptyList())
    }

    private fun isIdStart(c: Char) = c.isLetter() || c == '_' || c == '$' || c == '@'
    private fun isIdPart(c: Char) = c.isLetterOrDigit() || c == '_' || c == '$'

    private fun generic(code: String, sp: Spec, lang: String): List<CodeToken> {
        val out = ArrayList<CodeToken>()
        val n = code.length
        var i = 0
        val yaml = lang in setOf("yaml", "yml", "toml", "ini")
        val json = lang.startsWith("json")
        val css = lang in setOf("css", "scss", "less")
        while (i < n) {
            val c = code[i]
            // comments
            val lc = sp.lineComments.firstOrNull { code.startsWith(it, i) }
            if (lc != null && !(lc == "#" && css)) {
                val e = code.indexOf('\n', i).let { if (it < 0) n else it }
                out += CodeToken(i, e, CodeKind.Comment); i = e; continue
            }
            val bc = sp.block
            if (bc != null && code.startsWith(bc.first, i)) {
                val e = code.indexOf(bc.second, i + bc.first.length).let { if (it < 0) n else it + bc.second.length }
                out += CodeToken(i, e, CodeKind.Comment); i = e; continue
            }
            // strings
            if (sp.triple && (code.startsWith("\"\"\"", i) || (lang.startsWith("py") && code.startsWith("'''", i)))) {
                val q = code.substring(i, i + 3)
                val e = code.indexOf(q, i + 3).let { if (it < 0) n else it + 3 }
                out += CodeToken(i, e, CodeKind.Str); i = e; continue
            }
            if (c in sp.quotes || (c == '`' && sp.backtick)) {
                var e = i + 1
                while (e < n && code[e] != c && (c == '`' || code[e] != '\n')) { if (code[e] == '\\') e++; e++ }
                e = (e + 1).coerceAtMost(n)
                // a JSON/YAML key is a property, not a string
                var k = e
                while (k < n && code[k] == ' ') k++
                val isKey = (json || yaml) && k < n && code[k] == ':'
                out += CodeToken(i, e, if (isKey) CodeKind.Property else CodeKind.Str); i = e; continue
            }
            if (c.isDigit() || (c == '-' && json && i + 1 < n && code[i + 1].isDigit())) {
                var e = i + 1
                while (e < n && (code[e].isLetterOrDigit() || code[e] == '.' || code[e] == '_')) e++
                out += CodeToken(i, e, CodeKind.Number); i = e; continue
            }
            if (isIdStart(c) || (css && c == '-')) {
                var e = i + 1
                while (e < n && (isIdPart(e.let { code[it] }) || (css && code[e] == '-'))) e++
                val w = code.substring(i, e)
                val key = if (lang in setOf("sql", "postgres", "postgresql", "sqlite", "mysql")) w.lowercase() else w
                when {
                    key in sp.keywords -> out += CodeToken(i, e, CodeKind.Keyword)
                    yaml && lineKey(code, i, e) -> out += CodeToken(i, e, CodeKind.Property)
                    css && nextNonSpace(code, e) == ':' -> out += CodeToken(i, e, CodeKind.Property)
                    sp.types && w[0].isUpperCase() && w.length > 1 -> out += CodeToken(i, e, CodeKind.Type)
                    lang in setOf("sh", "bash", "shell", "zsh") && w.startsWith("$") -> out += CodeToken(i, e, CodeKind.Property)
                }
                i = e; continue
            }
            i++
        }
        return out
    }

    private fun nextNonSpace(code: String, from: Int): Char? {
        var k = from
        while (k < code.length && (code[k] == ' ' || code[k] == '\t')) k++
        return code.getOrNull(k)
    }

    /** A bare YAML word that sits at the start of its line (after indentation or `- `) and is followed by a colon. */
    private fun lineKey(code: String, s: Int, e: Int): Boolean {
        if (nextNonSpace(code, e) != ':') return false
        var k = s - 1
        while (k >= 0 && (code[k] == ' ' || code[k] == '-')) k--
        return k < 0 || code[k] == '\n'
    }

    private fun markup(code: String): List<CodeToken> {
        val out = ArrayList<CodeToken>()
        var i = 0
        val n = code.length
        while (i < n) {
            if (code.startsWith("<!--", i)) {
                val e = code.indexOf("-->", i + 4).let { if (it < 0) n else it + 3 }
                out += CodeToken(i, e, CodeKind.Comment); i = e; continue
            }
            if (code[i] == '<' && i + 1 < n && (code[i + 1].isLetter() || code[i + 1] == '/' || code[i + 1] == '!')) {
                var e = i + 1
                while (e < n && code[e] != '>' ) {
                    if (code[e] == '"' || code[e] == '\'') {
                        val q = code[e]
                        val close = code.indexOf(q, e + 1).let { if (it < 0) n - 1 else it }
                        out += CodeToken(e, close + 1, CodeKind.Str); e = close + 1; continue
                    }
                    e++
                }
                // the tag name
                var nameEnd = i + 1
                while (nameEnd < e && (code[nameEnd].isLetterOrDigit() || code[nameEnd] == '/' || code[nameEnd] == '!' || code[nameEnd] == '-')) nameEnd++
                out += CodeToken(i, nameEnd, CodeKind.Tag)
                // attributes: a word before `=`
                var k = nameEnd
                while (k < e) {
                    if (code[k].isLetter() && out.none { it.start <= k && k < it.end }) {
                        var w = k
                        while (w < e && (code[w].isLetterOrDigit() || code[w] == '-' || code[w] == ':' || code[w] == '@')) w++
                        if (w < n && nextNonSpace(code, w) == '=') out += CodeToken(k, w, CodeKind.Property)
                        k = w
                    } else k++
                }
                if (e < n) out += CodeToken(e, e + 1, CodeKind.Tag)
                i = (e + 1).coerceAtMost(n); continue
            }
            i++
        }
        return out.sortedBy { it.start }
    }

    private val MD_INLINE = Regex("""`[^`\n]+`|\*\*[^*\n]+\*\*|\[[^\]\n]*]\([^)\n]*\)""")

    private fun markdown(code: String): List<CodeToken> {
        val out = ArrayList<CodeToken>()
        var pos = 0
        for (line in code.split("\n")) {
            val t = line.trimStart()
            if (t.startsWith("#")) out += CodeToken(pos, pos + line.length, CodeKind.Heading)
            else if (t.startsWith(">")) out += CodeToken(pos, pos + line.length, CodeKind.Comment)
            else {
                if (Regex("^([-*+]|\\d+[.)])\\s").containsMatchIn(t)) out += CodeToken(pos + (line.length - t.length), pos + (line.length - t.length) + t.takeWhile { !it.isWhitespace() }.length, CodeKind.Operator)
                for (m in MD_INLINE.findAll(line)) out += CodeToken(pos + m.range.first, pos + m.range.last + 1, if (m.value.startsWith("`")) CodeKind.Str else CodeKind.Keyword)
            }
            pos += line.length + 1
        }
        return out.sortedBy { it.start }
    }
}
