// SPDX-License-Identifier: AGPL-3.0-only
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
        if (!lower.startsWith("http://")) return "Indirizzo del server non valido: $url"
        val host = hostOf(lower.removePrefix("http://")) ?: return "Indirizzo del server non valido: $url"
        return if (isPrivateHost(host)) null
        else "http:// è ammesso solo in LAN o su VPN: per $host usa https://"
    }

    /** Like [problem] but throws [IllegalArgumentException] (the onboarding shows its message). */
    fun require(url: String): String {
        problem(url)?.let { throw IllegalArgumentException(it) }
        return url
    }

    /** `host` from `host[:port][/path]`, IPv6 literals without brackets; null if empty. */
    internal fun hostOf(rest: String): String? {
        val authority = rest.substringBefore('/').substringBefore('?').substringBefore('#').substringAfterLast('@')
        if (authority.isEmpty()) return null
        val host = if (authority.startsWith("[")) authority.substringAfter('[').substringBefore(']')
        else authority.substringBefore(':')
        return host.trimEnd('.').ifEmpty { null }
    }

    fun isPrivateHost(host: String): Boolean {
        val h = host.lowercase().trimEnd('.')
        if (h.isEmpty()) return false
        if (h == "localhost" || h.endsWith(".localhost")) return true
        ipv4(h)?.let { return privateV4(it) }
        if (':' in h) return privateV6(h)
        if ('.' !in h) return h.all { it.isLetterOrDigit() || it == '-' }   // single-label LAN name
        return LAN_SUFFIXES.any { h.endsWith(it) }
    }

    private val LAN_SUFFIXES = listOf(".local", ".lan", ".home.arpa", ".internal")

    private fun ipv4(h: String): IntArray? {
        val parts = h.split('.')
        if (parts.size != 4) return null
        val out = IntArray(4)
        for ((i, p) in parts.withIndex()) {
            if (p.isEmpty() || p.length > 3 || !p.all { it.isDigit() }) return null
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
