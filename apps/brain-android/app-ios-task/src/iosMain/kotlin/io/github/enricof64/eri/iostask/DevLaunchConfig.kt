package io.github.enricof64.eri.iostask

import io.github.enricof64.eri.shared.profile.Profile
import io.github.enricof64.eri.shared.profile.ProfileStore
import io.github.enricof64.eri.shared.profile.SecretStorage
import platform.Foundation.NSLog
import platform.Foundation.NSUserDefaults
import kotlin.experimental.ExperimentalNativeApi
import kotlin.native.Platform

/**
 * DEBUG SEAM — development only, ignored in release builds. Until the onboarding screen is wired the app takes its
 * server and token from launch arguments, which iOS exposes through NSUserDefaults:
 *
 *   xcrun simctl launch <udid> <bundle id> -eriDevServer https://host -eriDevToken <token>
 */
internal class DevLaunchConfig(val server: String?, val token: String?) {
    /** Saves the launch-argument profile as the active one (same server = same profile, token updated). */
    suspend fun seed(profiles: ProfileStore) {
        val url = server ?: return
        val tok = token ?: return
        val existing = profiles.state.value.profiles.firstOrNull { it.serverUrl == url }
        val profile = existing ?: Profile(id = Profile.newId(), name = "Dev", serverUrl = url)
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
            )
            return cfg.takeIf { it.server != null }
        }
    }
}
