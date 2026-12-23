// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.desktopfiles

import java.io.File
import java.nio.file.Files
import java.nio.file.attribute.PosixFilePermissions
import kotlinx.serialization.Serializable
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.Json

private val json = Json { ignoreUnknownKeys = true; prettyPrint = true; encodeDefaults = true }

/** Where the app keeps its own things: `~/Library/Application Support/ERI Files` (a test passes a temporary folder). */
class AppDirs(val root: File) {
    val config get() = File(root, "config.json")
    val folders get() = File(root, "folders.json")
    val db get() = File(root, "eri-files.db")
    fun ensure(): AppDirs = apply { root.mkdirs() }

    companion object {
        fun default(): AppDirs =
            AppDirs(File(System.getProperty("user.home"), "Library/Application Support/ERI Files"))
    }
}

/**
 * The one account of this Mac. [serverUrl] is the brain-assist address; [filesUrl] the files address when it differs.
 * [token] is an `erif_` device token (the Files server's own credential) or the person's ERI token (it goes to brain-assist only,
 * which answers with a short-lived session: see FilesSession). [caFile]: a PEM with the authority of a server whose certificate is not
 * a public one, given to the sync engine (`--ca-file`). The file is readable by its owner only.
 */
@Serializable
data class MacConfig(val serverUrl: String = "", val filesUrl: String? = null, val token: String = "", val caFile: String? = null)

/**
 * The account on disk. With a [secrets] store (the Keychain) the token is NOT in `config.json`: the file says `"tokenIn": "keychain"` and
 * the token is read from there; a file written by an earlier version (the token in it) is moved to the Keychain the first time it is
 * read. Without one (or when the store refuses) the file keeps the token, mode 0600, as before.
 */
class ConfigStore(private val dirs: AppDirs, private val secrets: SecretStore = NoSecretStore) {
    @Serializable
    private data class OnDisk(val serverUrl: String = "", val filesUrl: String? = null, val token: String = "", val caFile: String? = null, val tokenIn: String? = null)

    fun load(): MacConfig? {
        val d = runCatching { json.decodeFromString<OnDisk>(dirs.config.readText()) }.getOrNull() ?: return null
        if (d.serverUrl.isBlank()) return null
        val token = when {
            d.tokenIn == KEYCHAIN -> secrets.get(ACCOUNT).orEmpty()
            else -> d.token.also { if (it.isNotBlank() && secrets.put(ACCOUNT, it)) writePrivate(dirs.config, json.encodeToString(d.copy(token = "", tokenIn = KEYCHAIN))) }
        }
        return token.takeIf { it.isNotBlank() }?.let { MacConfig(d.serverUrl, d.filesUrl, it, d.caFile) }
    }

    fun save(c: MacConfig) {
        val inKeychain = c.token.isNotBlank() && secrets.put(ACCOUNT, c.token)
        if (!inKeychain) secrets.delete(ACCOUNT)
        writePrivate(dirs.ensure().config, json.encodeToString(OnDisk(c.serverUrl, c.filesUrl, if (inKeychain) "" else c.token, c.caFile, if (inKeychain) KEYCHAIN else null)))
    }

    fun clear() {
        secrets.delete(ACCOUNT)
        dirs.config.delete()
    }

    companion object {
        const val KEYCHAIN = "keychain"
        const val ACCOUNT = "device-token"
    }
}

/** Writes [text] atomically into a file only its owner can read (it may hold a token). */
fun writePrivate(file: File, text: String) {
    file.absoluteFile.parentFile?.mkdirs()
    val tmp = File(file.absoluteFile.parentFile, file.name + ".tmp")
    Files.deleteIfExists(tmp.toPath())
    Files.createFile(tmp.toPath(), java.nio.file.attribute.PosixFilePermissions.asFileAttribute(PosixFilePermissions.fromString("rw-------")))
    tmp.writeText(text)
    Files.move(tmp.toPath(), file.toPath(), java.nio.file.StandardCopyOption.REPLACE_EXISTING, java.nio.file.StandardCopyOption.ATOMIC_MOVE)
}
