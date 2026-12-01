// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.history

/**
 * The link to one agent's board on the web (SPEC §434). The server builds it (`board_url`, only with the hand-off
 * record on, from its own public https address) and the apps only hand it to the system browser, so the check here
 * is that it is exactly that shape and nothing else: https, a host, `/?space=<work space>&board=<plain agent id>`.
 * An old server, a flag-off server or a odd value gives null, and the app shows no link.
 */
object BoardLink {
    private val SHAPE = Regex("^https://[A-Za-z0-9.-]+(:[0-9]{1,5})?/\\?space=ws_[0-9A-HJKMNP-TV-Z]{26}&board=[A-Za-z0-9_-]{1,64}$")

    fun safe(url: String?): String? = url?.takeIf { SHAPE.matches(it) }
}
