// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.data

/**
 * `java.net.URLEncoder.encode(s, "UTF-8")` without the JVM: letters, digits and `.-*_` stay, a space becomes `+`,
 * every other character is its UTF-8 bytes as upper-case `%XX`. The paths of the Matrix API (room ids with `!` and
 * `:`, transaction ids, `mxc://` servers) are built with it, so the output must stay exactly the same.
 */
internal fun urlEncode(s: String): String {
    val out = StringBuilder(s.length + 16)
    for (b in s.encodeToByteArray()) {
        val c = b.toInt() and 0xff
        when {
            c in 'a'.code..'z'.code || c in 'A'.code..'Z'.code || c in '0'.code..'9'.code ||
                c == '.'.code || c == '-'.code || c == '*'.code || c == '_'.code -> out.append(c.toChar())
            c == ' '.code -> out.append('+')
            else -> {
                out.append('%')
                out.append(HEX[c shr 4])
                out.append(HEX[c and 0xf])
            }
        }
    }
    return out.toString()
}

private const val HEX = "0123456789ABCDEF"
