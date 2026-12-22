// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared.net

/**
 * Which server addresses a NEW profile may use (multi-user audit, finding 21).
 *
 * `https://` is always fine. Plain `http://` sends the bearer token in clear,
 * so it is accepted only towards hosts that cannot be on the public internet:
 * private IPv4 ranges (10/8, 172.16/12, 192.168/16), loopback, link-local,
 * Tailscale's CGNAT range (100.64/10, an encrypted tunnel), IPv6 ULA/link-local,
 * `localhost`, single-label LAN names (`eri`) and the LAN-only suffixes
 * `.local`, `.lan`, `.home.arpa`, `.internal`.
 *
 * Checked where an address ENTERS the app (QR/link invite, onboarding,
 * change-token, pairing). Profiles saved before this rule keep working.
 */
object ServerUrlPolicy {
    /** Null when [url] (already normalized, with scheme) is acceptable; otherwise a message for the user. */
    fun problem(url: String): String? {
        val lower = url.trim().lowercase()
        if (lower.startsWith("https://")) return null
        if (!lower.startsWith("http://")) return "Invalid server address: $url"
        val host = hostOf(lower.removePrefix("http://")) ?: return "Invalid server address: $url"
        return if (isPrivateHost(host)) null
        else "http:// is allowed only on a LAN or VPN: use https:// for $host"
    }

    /** Like [problem] but throws [IllegalArgumentException] (the onboarding shows its message). */
    fun require(url: String): String {
        problem(url)?.let { throw IllegalArgumentException(it) }
        return url
    }

    /**
     * `host` from `host[:port][/path]`, IPv6 literals without brackets; null if empty OR if the text is ambiguous between
     * parsers. WHATWG/OkHttp/Ktor treat `\` as an authority delimiter (`http://8.8.8.8\@localhost` connects to 8.8.8.8)
     * and normalise fullwidth/IDNA characters (`０ｘ０８０８０８０８` -> 8.8.8.8), so anything outside plain ASCII
     * `[a-z0-9.-]` (IPv6: `[0-9a-f:.]`, no zone id) is refused BEFORE parsing. https still works for such hosts.
     */
    internal fun hostOf(rawRest: String): String? {
        if ('\\' in rawRest) return null
        val rest = rawRest.lowercase()
        val authority = rest.substringBefore('/').substringBefore('?').substringBefore('#').substringAfterLast('@')
        if (authority.isEmpty()) return null
        val host: String
        val port: String
        if (authority.startsWith("[")) {
            host = authority.substringAfter('[').substringBefore(']')
            if (']' !in authority) return null
            val after = authority.substringAfter(']')
            if (after.isNotEmpty() && !after.startsWith(":")) return null
            port = after.removePrefix(":")
            if (!host.all { it in '0'..'9' || it in 'a'..'f' || it == ':' || it == '.' }) return null
        } else {
            host = authority.substringBefore(':')
            port = authority.substringAfter(':', "")
            if (!host.all { it in 'a'..'z' || it in '0'..'9' || it == '.' || it == '-' || it == '_' }) return null
        }
        if (!port.all { it in '0'..'9' }) return null
        return host.trimEnd('.').ifEmpty { null }
    }

    fun isPrivateHost(host: String): Boolean {
        val h = host.lowercase().trimEnd('.')
        if (h.isEmpty() || h.any { it.code > 127 }) return false   // non-ASCII: a parser may normalise it to anything
        if (h == "localhost" || h.endsWith(".localhost")) return true
        ipv4(h)?.let { return privateV4(it) }
        if (':' in h) return privateV6(h)
        if ('.' !in h) return h.all { it in 'a'..'z' || it in '0'..'9' || it == '-' } && !numericLabel(h)   // single-label LAN name
        return LAN_SUFFIXES.any { h.endsWith(it) }
    }

    private val LAN_SUFFIXES = listOf(".local", ".lan", ".home.arpa", ".internal")

    /**
     * A label a URL parser may read as a NUMBER (`2130706433`, `0x7f000001`): the system resolver (and WHATWG) turn it
     * into an IPv4 address that can be public, so it is never a "LAN name". Deny in doubt: https still works.
     */
    private fun numericLabel(h: String): Boolean =
        h.all { it in '0'..'9' } || (h.startsWith("0x") && h.length > 2 && h.drop(2).all { it in '0'..'9' || it in 'a'..'f' })

    private fun ipv4(h: String): IntArray? {
        val parts = h.split('.')
        if (parts.size != 4) return null
        val out = IntArray(4)
        for ((i, p) in parts.withIndex()) {
            if (p.isEmpty() || p.length > 3 || !p.all { it in '0'..'9' }) return null
            // `010` is 8 for the resolver (octal), not 10: a leading zero is ambiguous, so the host is not "private"
            if (p.length > 1 && p[0] == '0') return null
            val n = p.toInt()
            if (n > 255) return null
            out[i] = n
        }
        return out
    }

    private fun privateV4(a: IntArray): Boolean = when {
        a[0] == 10 -> true
        a[0] == 127 -> true
        a[0] == 172 && a[1] in 16..31 -> true
        a[0] == 192 && a[1] == 168 -> true
        a[0] == 169 && a[1] == 254 -> true
        a[0] == 100 && a[1] in 64..127 -> true   // Tailscale / CGNAT
        else -> false
    }

    private fun privateV6(h: String): Boolean {
        if (h == "::1") return true
        val first = h.substringBefore(':').ifEmpty { return false }
        val v = first.toIntOrNull(16) ?: return false
        return (v and 0xfe00) == 0xfc00 ||   // fc00::/7 unique local
            (v and 0xffc0) == 0xfe80          // fe80::/10 link-local
    }
}
