// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.devices

/**
 * A tiny XML reader for what scanners answer (eSCL capabilities and status): elements, attributes, text, CDATA, comments, the
 * declaration and the five entities. Namespaces are dropped (`scan:Platen` and `Platen` are the same name): eSCL devices use
 * different prefixes for the same namespace. No DTD, no entity definitions, no processing: a `<!DOCTYPE` is refused, so a hostile
 * device cannot ask for entity expansion. Input and depth are capped.
 */
class XmlNode(val name: String, val attrs: Map<String, String>, val children: List<XmlNode>, val text: String) {
    fun child(name: String): XmlNode? = children.firstOrNull { it.name == name }
    fun all(name: String): List<XmlNode> = children.filter { it.name == name }

    /** The text of the first descendant on [path] (names separated by `/`), trimmed; null when absent or empty. */
    fun at(path: String): XmlNode? {
        var n: XmlNode = this
        for (p in path.split('/')) n = n.child(p) ?: return null
        return n
    }
    fun textAt(path: String): String? = at(path)?.text?.trim()?.takeIf { it.isNotEmpty() }
    fun allAt(path: String): List<XmlNode> {
        val parts = path.split('/')
        var level = listOf(this)
        for (p in parts) level = level.flatMap { it.all(p) }
        return level
    }
}

class XmlException(message: String) : Exception(message)

object Xml {
    const val MAX_CHARS = 512 * 1024
    const val MAX_DEPTH = 40

    fun parse(src: String): XmlNode {
        if (src.length > MAX_CHARS) throw XmlException("too large")
        return Reader(src).document()
    }

    private class Reader(val s: String) {
        var i = 0

        fun document(): XmlNode {
            var root: XmlNode? = null
            while (true) {
                skipSpace()
                if (i >= s.length) break
                when {
                    s.startsWith("<?", i) -> skipTo("?>")
                    s.startsWith("<!--", i) -> skipTo("-->")
                    s.startsWith("<!DOCTYPE", i) || s.startsWith("<!doctype", i) -> throw XmlException("DOCTYPE not accepted")
                    s[i] == '<' -> { if (root != null) throw XmlException("two roots"); root = element(0) }
                    else -> throw XmlException("text outside the root")
                }
            }
            return root ?: throw XmlException("no root")
        }

        private fun skipSpace() { while (i < s.length && s[i].isWhitespace()) i++ }

        private fun skipTo(end: String) {
            val j = s.indexOf(end, i)
            if (j < 0) throw XmlException("unterminated")
            i = j + end.length
        }

        private fun localName(raw: String) = raw.substringAfter(':')

        private fun element(depth: Int): XmlNode {
            if (depth > MAX_DEPTH) throw XmlException("too deep")
            i++ // <
            val start = i
            while (i < s.length && !s[i].isWhitespace() && s[i] != '>' && s[i] != '/') i++
            val name = localName(s.substring(start, i))
            if (name.isEmpty()) throw XmlException("empty name")
            val attrs = LinkedHashMap<String, String>()
            while (true) {
                skipSpace()
                if (i >= s.length) throw XmlException("unterminated tag")
                val c = s[i]
                if (c == '/') {
                    if (!s.startsWith("/>", i)) throw XmlException("bad tag end")
                    i += 2
                    return XmlNode(name, attrs, emptyList(), "")
                }
                if (c == '>') { i++; break }
                val a0 = i
                while (i < s.length && s[i] != '=' && !s[i].isWhitespace() && s[i] != '>' && s[i] != '/') i++
                val rawName = s.substring(a0, i)
                val an = localName(rawName)
                skipSpace()
                if (i >= s.length || s[i] != '=') throw XmlException("attribute without value")
                i++
                skipSpace()
                if (i >= s.length || (s[i] != '"' && s[i] != '\'')) throw XmlException("unquoted attribute")
                val q = s[i]; i++
                val e = s.indexOf(q, i)
                if (e < 0) throw XmlException("unterminated attribute")
                if (rawName != "xmlns" && !rawName.startsWith("xmlns:")) attrs[an] = decode(s.substring(i, e))
                i = e + 1
            }
            val kids = ArrayList<XmlNode>()
            val text = StringBuilder()
            while (true) {
                if (i >= s.length) throw XmlException("unterminated element $name")
                if (s[i] == '<') {
                    when {
                        s.startsWith("</", i) -> {
                            val e = s.indexOf('>', i)
                            if (e < 0) throw XmlException("unterminated end tag")
                            val close = localName(s.substring(i + 2, e).trim())
                            if (close != name) throw XmlException("mismatched </$close> for <$name>")
                            i = e + 1
                            return XmlNode(name, attrs, kids, text.toString())
                        }
                        s.startsWith("<!--", i) -> skipTo("-->")
                        s.startsWith("<![CDATA[", i) -> {
                            val e = s.indexOf("]]>", i)
                            if (e < 0) throw XmlException("unterminated CDATA")
                            text.append(s, i + 9, e); i = e + 3
                        }
                        s.startsWith("<?", i) -> skipTo("?>")
                        else -> kids.add(element(depth + 1))
                    }
                } else {
                    val e = s.indexOf('<', i).let { if (it < 0) s.length else it }
                    text.append(decode(s.substring(i, e))); i = e
                }
            }
        }

        private fun decode(t: String): String {
            if ('&' !in t) return t
            val b = StringBuilder()
            var k = 0
            while (k < t.length) {
                val c = t[k]
                if (c != '&') { b.append(c); k++; continue }
                val e = t.indexOf(';', k)
                if (e < 0 || e - k > 10) { b.append(c); k++; continue }
                when (val ent = t.substring(k + 1, e)) {
                    "amp" -> b.append('&'); "lt" -> b.append('<'); "gt" -> b.append('>'); "quot" -> b.append('"'); "apos" -> b.append('\'')
                    else -> {
                        val code = when {
                            ent.startsWith("#x") || ent.startsWith("#X") -> ent.drop(2).toIntOrNull(16)
                            ent.startsWith("#") -> ent.drop(1).toIntOrNull()
                            else -> null
                        }
                        if (code != null && code in 1..0xFFFF) b.append(code.toChar()) else b.append(t, k, e + 1)
                    }
                }
                k = e + 1
            }
            return b.toString()
        }
    }

    /** Escapes text for an element body. */
    fun esc(t: String): String = t.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
}
