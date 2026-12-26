// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.desktopfiles

import java.net.InetAddress
import java.net.URI

/**
 * Which addresses the Mac app talks to. The ERI token and the device token go in the clear over plain `http://`, so that is allowed only to
 * this machine (`localhost`, `127.0.0.0/8`, `::1`): the same rule as the sync engine's, which also refuses it. `https://` is always fine.
 */
object TransportPolicy {
    /** True for an `http://` address whose host is not loopback. A blank or unparsable address is not judged here (it is "not configured"). */
    fun refusesPlainHttp(url: String?): Boolean {
        val u = url?.trim().orEmpty()
        if (!u.startsWith("http://", ignoreCase = true)) return false
        val host = runCatching { URI(u).host }.getOrNull()?.trim('[', ']')?.trimEnd('.')?.lowercase()
            ?: return true // "http://" with no readable host: refuse rather than guess
        return !isLoopback(host)
    }

    fun refusesAny(vararg urls: String?) = urls.any { refusesPlainHttp(it) }

    private fun isLoopback(host: String): Boolean {
        if (host == "localhost") return true
        // only a literal address counts: a name is never resolved here (a name that points to loopback today may not tomorrow)
        val literal = Regex("""^\d{1,3}(\.\d{1,3}){3}$""").matches(host) || host.contains(':')
        return literal && runCatching { InetAddress.getByName(host).isLoopbackAddress }.getOrDefault(false)
    }
}
