// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.iosbrain

import io.github.enricof64.eri.shared.profile.Profile
import io.github.enricof64.eri.shared.profile.ProfileStore
import io.github.enricof64.eri.shared.profile.SecretStorage
import platform.Foundation.NSLog
import platform.Foundation.NSUserDefaults
import kotlin.experimental.ExperimentalNativeApi
import kotlin.native.Platform

/**
 * DEBUG SEAM — development only, ignored in release builds. A pairing without a camera (the simulator has none):
 *
 *   xcrun simctl launch <udid> <bundle id> -eriDevServer https://host -eriDevToken <token>
 *   ... -eriDevFixture YES            the chat tab and the sections (Notifiche, Memorie, Agenda, Diario) on scripted fakes (no network)
 *   ... -eriDevWorkFixture YES      the Lavoro lens (Oggi, Progetti, Ticket) on a scripted server (WorkFixture): own profile, lens on, no network
 *                                   + -eriDevWorkTab today|projects|tickets|eri|more, -eriDevWorkTicket APP-12 (opens the ticket sheet), -eriDevWorkProject pr_x[:file|architettura|codice|...]
 *   ... -eriDevLink <brain:// url>   handles that link at start, as `.onOpenURL` does (`simctl openurl` asks «Open in…?» and cannot be tapped headless)
 *   ... -eriDevWorkChat <project id>:<project|private>:<draft>  starts that work chat; -eriDevWorkProfile YES opens the profile page over the lens
 *   ... -eriDevOpenChat <id>        opens that conversation in the chat tab (fixture chats: fx-long, fx-trip, fx-bills)
 *   ... -eriDevTab <name>             opens a tab or section at start: today, agenda, agenda-week, agenda-month, eri, memories, more, notifications, journal, settings,
 *                                     health, finance, contacts, wiki, calls, files, system
 *
 * (Today has no fixture: it needs a server. A copy of the one in :app-ios-chat, which stays untouched.)
 */
internal class DevLaunchConfig(val server: String?, val token: String?, val fixture: Boolean, val tab: String? = null, val openChat: String? = null, val workFixture: Boolean = false, val workTab: String? = null, val workTicket: String? = null, val workProject: String? = null, val link: String? = null, val workChat: String? = null, val workProfile: Boolean = false) {
    /** Saves the launch-argument profile as the active one (same server = same profile, token updated). */
    suspend fun seed(profiles: ProfileStore) {
        if (workFixture) {
            // SPEC 681.6: a profile with no server (every request is answered by WorkFixture) and the Lavoro lens on
            val p = profiles.state.value.profiles.firstOrNull { it.userId == io.github.enricof64.eri.brainshell.work.WorkFixture.USER }
                ?: Profile(id = Profile.newId(), name = "Dev", serverUrl = "https://work-fixture.example", userId = io.github.enricof64.eri.brainshell.work.WorkFixture.USER, displayName = "Dev Sample")
            profiles.save(p, "fixture")
            profiles.setActive(p.id)
            return
        }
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
                fixture = d.boolForKey("eriDevFixture"),
                tab = d.stringForKey("eriDevTab")?.takeIf { it.isNotBlank() },
                openChat = d.stringForKey("eriDevOpenChat")?.takeIf { it.isNotBlank() },
                workFixture = d.boolForKey("eriDevWorkFixture"),
                workTab = d.stringForKey("eriDevWorkTab")?.takeIf { it.isNotBlank() },
                workTicket = d.stringForKey("eriDevWorkTicket")?.takeIf { it.isNotBlank() },
                workProject = d.stringForKey("eriDevWorkProject")?.takeIf { it.isNotBlank() },
                link = d.stringForKey("eriDevLink")?.takeIf { it.isNotBlank() },
                workChat = d.stringForKey("eriDevWorkChat")?.takeIf { it.isNotBlank() },
                workProfile = d.boolForKey("eriDevWorkProfile"),
            )
            return cfg.takeIf { it.server != null || it.fixture || it.tab != null || it.workFixture }
        }
    }
}
