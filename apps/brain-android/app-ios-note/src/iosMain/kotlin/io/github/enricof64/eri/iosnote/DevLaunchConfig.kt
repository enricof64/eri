// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.iosnote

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
 *   ... -eriDevFixture YES            an in-memory notes server (no network) with a few generic notes
 *   ... -eriDevOpen "Weekend trip"    open the note with that title once the first sync has run
 *   ... -eriDevSearch "gro"           start with that text in the search box
 *   ... -eriDevDrawer YES             start with the folders drawer open
 *   ... -eriDevPreview YES            open the note in the rendered Preview (with -eriDevOpen)
 *   ... -eriDevScreen trash|settings   start on that screen
 *   ... -eriDevEri YES               open the «Ask ERI» popup when a note opens (with -eriDevOpen; the fixture answers)
 *   ... -eriDevCanned YES         the photo and mic buttons use canned data (fixture only: no picker, no microphone)
 *   ... -eriDevRemind YES        open the «Remind me» dialog when a note opens (with -eriDevOpen)
 *   ... -eriDevNewText "text"         start a new note with this text at start
 */
internal class DevLaunchConfig(
    val server: String?,
    val token: String?,
    val fixture: Boolean,
    val open: String?,
    val search: String?,
    val newText: String?,
    val drawer: Boolean = false,
    val preview: Boolean = false,
    val screen: String? = null,
    val eri: Boolean = false,
    val canned: Boolean = false,
    val remind: Boolean = false,
) {
    /** Saves the launch-argument profile as the active one (same server = same profile, token updated). */
    suspend fun seed(profiles: ProfileStore) {
        val url = server ?: if (fixture) "https://fixture.invalid" else return
        val tok = token ?: if (fixture) "fixture" else return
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
                fixture = d.boolForKey("eriDevFixture"),
                open = d.stringForKey("eriDevOpen")?.takeIf { it.isNotBlank() },
                search = d.stringForKey("eriDevSearch")?.takeIf { it.isNotBlank() },
                newText = d.stringForKey("eriDevNewText")?.takeIf { it.isNotBlank() },
                drawer = d.boolForKey("eriDevDrawer"),
                preview = d.boolForKey("eriDevPreview"),
                screen = d.stringForKey("eriDevScreen")?.takeIf { it.isNotBlank() },
                eri = d.boolForKey("eriDevEri"),
                canned = d.boolForKey("eriDevCanned"),
                remind = d.boolForKey("eriDevRemind"),
            )
            return cfg.takeIf { it.server != null || it.fixture || it.open != null || it.search != null || it.newText != null }
        }
    }
}
