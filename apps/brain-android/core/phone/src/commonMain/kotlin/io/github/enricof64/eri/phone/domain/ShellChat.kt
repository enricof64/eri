// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.phone.domain

/**
 * What the shell-side service may start in another Android user (SPEC §189.17): only a
 * WhatsApp chat link, only in WhatsApp or WhatsApp Business, only a plausible user id. The
 * command is an argument list (no shell parsing), so nothing in [uri] can become a command.
 */
object ShellChat {
    private val WA = Regex("^https://wa\\.me/[0-9]{6,15}$")
    private val PACKAGES = setOf("com.whatsapp", "com.whatsapp.w4b")

    fun allowed(uri: String, pkg: String, userId: Int): Boolean = WA.matches(uri) && pkg in PACKAGES && userId in 1..999

    fun command(uri: String, pkg: String, userId: Int): List<String> =
        listOf("am", "start", "--user", userId.toString(), "-a", "android.intent.action.VIEW", "-d", uri, "-p", pkg)

    // §189.31: a WhatsApp voice call from the car (no screen: an app may not start an activity
    // from the background, the shell may) — only a contacts data row, only WhatsApp's call types
    private val ROW = Regex("^content://com\\.android\\.contacts/data/[0-9]{1,12}$")
    private val CALL_MIME = Regex("^vnd\\.android\\.cursor\\.item/vnd\\.com\\.whatsapp(\\.w4b)?\\.voip\\.call$")

    fun callAllowed(row: String, mime: String, pkg: String): Boolean = ROW.matches(row) && CALL_MIME.matches(mime) && pkg in PACKAGES

    fun callCommand(row: String, mime: String, pkg: String): List<String> =
        listOf("am", "start", "--user", "current", "-a", "android.intent.action.VIEW", "-d", row, "-t", mime, "-p", pkg)
}
