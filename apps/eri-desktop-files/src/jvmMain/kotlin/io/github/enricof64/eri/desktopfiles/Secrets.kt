// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.desktopfiles

import java.util.concurrent.TimeUnit

/** Where the device token lives when it is not in the config file. Failures are `false` / null, never an exception. */
interface SecretStore {
    fun put(account: String, secret: String): Boolean
    fun get(account: String): String?
    fun delete(account: String)
}

/** No secret store: the config file keeps the token (mode 0600), as it did before the Keychain. */
object NoSecretStore : SecretStore {
    override fun put(account: String, secret: String) = false
    override fun get(account: String): String? = null
    override fun delete(account: String) = Unit
}

/**
 * The macOS Keychain, through `/usr/bin/security`. The secret never appears in the command line of a process (`ps` shows it to every
 * user): the commands go to `security -i` on its standard input. A secret with a character the interactive parser would read
 * differently (a space, a quote, a backslash, a control character) is refused here and stays in the file.
 */
class KeychainSecretStore(
    private val service: String = SERVICE,
    private val binary: String = "/usr/bin/security",
    private val keychain: String? = null,
) : SecretStore {
    override fun put(account: String, secret: String): Boolean {
        if (!safe(secret) || !safe(account)) return false
        val cmd = buildString {
            append("add-generic-password -U -s ").append(quote(service)).append(" -a ").append(quote(account)).append(" -w ").append(quote(secret))
            keychain?.let { append(' ').append(quote(it)) }
            append('\n')
        }
        return run(listOf("-i"), cmd)?.let { it.first == 0 } == true
    }

    override fun get(account: String): String? {
        if (!safe(account)) return null
        val args = buildList {
            addAll(listOf("find-generic-password", "-s", service, "-a", account, "-w"))
            keychain?.let { add(it) }
        }
        val r = run(args, null) ?: return null
        return r.second.trimEnd('\n').takeIf { r.first == 0 && it.isNotEmpty() }
    }

    override fun delete(account: String) {
        if (!safe(account)) return
        run(buildList { addAll(listOf("delete-generic-password", "-s", service, "-a", account)); keychain?.let { add(it) } }, null)
    }

    private fun run(args: List<String>, stdin: String?): Pair<Int, String>? = runCatching {
        val p = ProcessBuilder(listOf(binary) + args).redirectErrorStream(false).start()
        if (stdin != null) p.outputStream.use { it.write(stdin.toByteArray()) } else p.outputStream.close()
        val out = p.inputStream.bufferedReader().readText()
        p.errorStream.readAllBytes()
        if (!p.waitFor(20, TimeUnit.SECONDS)) { p.destroyForcibly(); return null }
        p.exitValue() to out
    }.getOrNull()

    companion object {
        const val SERVICE = "ERI Files"
        fun safe(s: String) = s.isNotEmpty() && s.none { it.isWhitespace() || it == '"' || it == '\'' || it == '\\' || it.code < 32 || it.code == 127 }
        private fun quote(s: String) = "\"$s\""

        /** The Keychain on a Mac with `security`; [NoSecretStore] anywhere else, or when `ERI_FILES_NO_KEYCHAIN` is set. */
        fun ifAvailable(): SecretStore =
            if (System.getProperty("os.name").orEmpty().startsWith("Mac") && System.getenv("ERI_FILES_NO_KEYCHAIN").isNullOrEmpty() &&
                java.io.File("/usr/bin/security").canExecute()) KeychainSecretStore() else NoSecretStore
    }
}
