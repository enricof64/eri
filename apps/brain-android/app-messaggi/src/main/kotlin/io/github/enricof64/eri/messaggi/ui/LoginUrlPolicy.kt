// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.ui

/**
 * Which pages the sign-in WebViews may show (security audit 2026-11-29). The login URL and the user agent come from the bridge
 * (the server): a compromised server or bridge could otherwise put a phishing page inside the app. Only https, no credentials in
 * the URL, and a host that is the site's own (or the account provider it hands over to) is accepted; everything else is not loaded.
 * Pure Kotlin, no Android classes: unit tested.
 */
internal object LoginUrlPolicy {
    /** Instagram signs in on its own hosts and may hand over to Facebook ("Continue with Facebook"). */
    val INSTAGRAM = listOf("instagram.com", "facebook.com")

    /** Google Messages' relink: Google's account pages only. */
    val GOOGLE = listOf("google.com")

    /** The host of an `https://` URL without user info, lower-cased, or null when the URL is not a plain https address. */
    fun httpsHost(url: String?): String? {
        val u = url?.trim().orEmpty()
        if (!u.startsWith("https://", ignoreCase = true)) return null
        val rest = u.substring("https://".length)
        val authority = rest.substringBefore('/').substringBefore('?').substringBefore('#')
        if (authority.isEmpty() || '@' in authority || '\\' in u) return null
        val host = authority.substringBefore(':').trim('.').lowercase()
        if (host.isEmpty() || host.any { !(it.isLetterOrDigit() || it == '-' || it == '.') }) return null
        val port = authority.substringAfter(':', "")
        if (':' in authority && port != "443") return null
        return host
    }

    /** [url] is https and its host is one of [allowed] or a subdomain of one. */
    fun allows(url: String?, allowed: List<String>): Boolean {
        val host = httpsHost(url) ?: return false
        return allowed.any { host == it || host.endsWith(".$it") }
    }
}
