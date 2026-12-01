// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.nav

/**
 * Un URI `schema://host/percorso?query` letto a mano, in Kotlin comune.
 *
 * Non si usa `java.net.URI` né `android.net.Uri` perché commonMain deve restare
 * senza piattaforma (SPEC §0, PureCommonMainTest). Serve poco: lo schema,
 * l'host, i segmenti e i parametri della query decodificati.
 */
data class BrainUri(
    val scheme: String,
    val host: String,
    val pathSegments: List<String>,
    val query: Map<String, String>,
) {
    companion object {
        fun parse(raw: String): BrainUri? {
            val s = raw.trim()
            val schemeEnd = s.indexOf("://")
            if (schemeEnd <= 0) return null
            val scheme = s.substring(0, schemeEnd).lowercase()
            if (!scheme.all { it.isLetterOrDigit() || it == '+' || it == '-' || it == '.' }) return null
            var rest = s.substring(schemeEnd + 3)
            val hash = rest.indexOf('#')
            if (hash >= 0) rest = rest.substring(0, hash)
            val q = rest.indexOf('?')
            val queryPart = if (q >= 0) rest.substring(q + 1) else ""
            val hostAndPath = if (q >= 0) rest.substring(0, q) else rest
            val slash = hostAndPath.indexOf('/')
            val host = (if (slash >= 0) hostAndPath.substring(0, slash) else hostAndPath).lowercase()
            val path = if (slash >= 0) hostAndPath.substring(slash + 1) else ""
            val segments = path.split('/').filter { it.isNotEmpty() }.map { percentDecode(it, plusIsSpace = false) }
            val query = LinkedHashMap<String, String>()
            if (queryPart.isNotEmpty()) {
                for (pair in queryPart.split('&')) {
                    if (pair.isEmpty()) continue
                    val eq = pair.indexOf('=')
                    val k = percentDecode(if (eq >= 0) pair.substring(0, eq) else pair, plusIsSpace = true)
                    val v = if (eq >= 0) percentDecode(pair.substring(eq + 1), plusIsSpace = true) else ""
                    if (k.isNotEmpty() && k !in query) query[k] = v
                }
            }
            return BrainUri(scheme, host, segments, query)
        }

        /** `%XX` → byte, poi UTF-8. Una sequenza malformata resta com'è. */
        fun percentDecode(s: String, plusIsSpace: Boolean): String {
            if ('%' !in s && !(plusIsSpace && '+' in s)) return s
            val out = ArrayList<Byte>(s.length)
            val run = StringBuilder()
            fun flush() { if (run.isNotEmpty()) { run.toString().encodeToByteArray().forEach { out.add(it) }; run.clear() } }
            var i = 0
            while (i < s.length) {
                val c = s[i]
                if (c == '%' && i + 2 < s.length) {
                    val hi = s[i + 1].digitToIntOrNull(16)
                    val lo = s[i + 2].digitToIntOrNull(16)
                    if (hi != null && lo != null) {
                        flush(); out.add(((hi shl 4) or lo).toByte()); i += 3; continue
                    }
                }
                run.append(if (c == '+' && plusIsSpace) ' ' else c)
                i++
            }
            flush()
            return out.toByteArray().decodeToString()
        }

        /** Codifica un valore per la query (RFC 3986, caratteri non riservati in chiaro). */
        fun percentEncode(s: String): String = buildString {
            for (b in s.encodeToByteArray()) {
                val c = (b.toInt() and 0xff)
                val ch = c.toChar()
                if (ch.isLetterOrDigit() && c < 0x80 || ch in "-._~") append(ch)
                else { append('%'); append(HEX[c shr 4]); append(HEX[c and 0x0f]) }
            }
        }

        private const val HEX = "0123456789ABCDEF"
    }
}
