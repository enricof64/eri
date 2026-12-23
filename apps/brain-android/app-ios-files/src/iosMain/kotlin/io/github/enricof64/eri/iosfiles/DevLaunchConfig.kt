// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.iosfiles

import io.github.enricof64.eri.shared.profile.Profile
import io.github.enricof64.eri.shared.profile.ProfileStore
import io.github.enricof64.eri.shared.profile.SecretStorage
import platform.Foundation.NSLog
import platform.Foundation.NSUserDefaults
import kotlin.experimental.ExperimentalNativeApi
import kotlin.native.Platform

/**
 * DEBUG SEAM — development only, ignored in release builds. The app takes its server and token from launch arguments, which iOS
 * exposes through NSUserDefaults:
 *
 *   xcrun simctl launch <udid> <bundle id> -eriDevServer https://host -eriDevToken <token> [-eriDevFilesUrl https://files-host]
 *   ... -eriDevFixture YES                 the demo (invented files, a real PDF among them), no network
 *   ... -eriDevOpen "alice/Reports"        open that folder once the first list has arrived
 *   ... -eriDevOpen "alice/Reports/Quarterly summary.pdf"   open that file in the viewer
 */
internal class DevLaunchConfig(
    val server: String?,
    val token: String?,
    val filesUrl: String?,
    val fixture: Boolean,
    val open: String?,
) {
    /** Saves the launch-argument profile as the active one (same server = same profile, token updated). */
    suspend fun seed(profiles: ProfileStore) {
        val url = server ?: return
        val tok = token ?: return
        val existing = profiles.state.value.profiles.firstOrNull { it.serverUrl == url }
        val profile = (existing ?: Profile(id = Profile.newId(), name = "Dev", serverUrl = url)).copy(filesUrl = filesUrl)
        profiles.save(profile, tok)
        profiles.setActive(profile.id)
    }

    /** Keychain first, memory when the Keychain does not give the token back (logged). */
    class MemoryFallback(private val inner: SecretStorage) : SecretStorage {
        private val mem = mutableMapOf<String, String>()
        override fun get(key: String): String? = inner.get(key) ?: mem[key]?.also { NSLog("DevLaunchConfig: Keychain gave no token, using memory") }
        override fun put(key: String, value: String) { mem[key] = value; inner.put(key, value) }
        override fun remove(key: String) { mem.remove(key); inner.remove(key) }
    }

    companion object {
        @OptIn(ExperimentalNativeApi::class)
        fun read(): DevLaunchConfig? {
            if (!Platform.isDebugBinary) return null
            val d = NSUserDefaults.standardUserDefaults
            val cfg = DevLaunchConfig(
                server = d.stringForKey("eriDevServer")?.takeIf { it.isNotBlank() },
                token = d.stringForKey("eriDevToken")?.takeIf { it.isNotBlank() },
                filesUrl = d.stringForKey("eriDevFilesUrl")?.takeIf { it.isNotBlank() },
                fixture = d.boolForKey("eriDevFixture"),
                open = d.stringForKey("eriDevOpen")?.takeIf { it.isNotBlank() },
            )
            return cfg.takeIf { it.server != null || it.fixture || it.open != null }
        }
    }
}
