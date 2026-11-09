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
}
