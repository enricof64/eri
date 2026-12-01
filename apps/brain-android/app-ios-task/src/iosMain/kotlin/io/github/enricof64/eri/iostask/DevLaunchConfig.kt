// SPDX-License-Identifier: AGPL-3.0-only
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
 *   xcrun simctl launch <udid> <bundle id> -eriDevFixture YES     (invented tasks in a throwaway database, no server)
 *   ... -eriDevFixture KEEP    (same, but an existing database is kept: to test persistence across a kill)
 */
internal class DevLaunchConfig(val server: String?, val token: String?, val fixture: Boolean = false, val keep: Boolean = false) {
    /** Saves the launch-argument profile as the active one (same server = same profile, token updated). */
    suspend fun seed(profiles: ProfileStore) {
        val url = server ?: (if (fixture) "http://127.0.0.1:9" else return)
        val tok = token ?: (if (fixture) "dev" else return)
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
        /** `-eriDevView inbox|list:home`, `-eriDevSearch text`, `-eriDevDraft "text"`, `-eriDevOpen "Task title"` (the sheet; with `-eriDevOpenEditor YES` the full editor). */
        @OptIn(ExperimentalNativeApi::class)
        fun readState(): io.github.enricof64.eri.tasks.ui.TasksDev? {
            if (!Platform.isDebugBinary) return null
            val d = NSUserDefaults.standardUserDefaults
            fun arg(k: String) = d.stringForKey(k)?.takeIf { it.isNotBlank() }
            return io.github.enricof64.eri.tasks.ui.TasksDev(arg("eriDevView"), arg("eriDevSearch"), arg("eriDevDraft"), arg("eriDevOpen"), arg("eriDevOpenEditor") != null, arg("eriDevDrawer") != null, arg("eriDevSettings") != null)
        }

        @OptIn(ExperimentalNativeApi::class)
        fun read(): DevLaunchConfig? {
            if (!Platform.isDebugBinary) return null
            val d = NSUserDefaults.standardUserDefaults
            val cfg = DevLaunchConfig(
                server = d.stringForKey("eriDevServer")?.takeIf { it.isNotBlank() },
                token = d.stringForKey("eriDevToken")?.takeIf { it.isNotBlank() },
                fixture = d.stringForKey("eriDevFixture")?.isNotBlank() == true,
                keep = d.stringForKey("eriDevFixture") == "KEEP",
            )
            return cfg.takeIf { it.server != null || it.fixture }
        }
    }
}
