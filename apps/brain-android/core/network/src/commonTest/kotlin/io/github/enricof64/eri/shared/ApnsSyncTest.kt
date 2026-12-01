// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.profile.AccountManager
import io.github.enricof64.eri.shared.profile.InMemoryKeyValueStorage
import io.github.enricof64.eri.shared.profile.InMemorySecretStorage
import io.github.enricof64.eri.shared.profile.PersistentProfileStore
import io.github.enricof64.eri.shared.profile.Profile
import io.github.enricof64.eri.shared.push.ApnsRegistration
import io.github.enricof64.eri.shared.push.ApnsRemote
import io.github.enricof64.eri.shared.push.ApnsSync
import io.github.enricof64.eri.shared.push.ApnsToken
import io.github.enricof64.eri.shared.push.ApnsUnregistration
import io.github.enricof64.eri.shared.push.PushLinkInbox
import io.github.enricof64.eri.shared.model.Me
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

// Fictional users and tokens only.
class ApnsSyncTest {
    private val kv = InMemoryKeyValueStorage()
    private val profiles = PersistentProfileStore(InMemoryKeyValueStorage(), InMemorySecretStorage())
    private val registered = mutableListOf<Pair<String, ApnsRegistration>>()
    private val unregistered = mutableListOf<Pair<String, ApnsUnregistration>>()
    private var failing = emptySet<String>()
    private val remote = object : ApnsRemote {
        override suspend fun register(profileId: String, body: ApnsRegistration) {
            if (profileId in failing) throw BrainApiException(501, "apns.disabled", "off")
            registered += profileId to body
        }
        override suspend fun unregister(profileId: String, body: ApnsUnregistration) {
            unregistered += profileId to body
            if (profileId in failing) throw BrainApiException(0, "network", "down")
        }
    }
    private val sync = ApnsSync(profiles, kv, remote, "chat", "io.github.enricof64.eri.chat.ios", { "iphone-1" }, { "it-IT" })
    private val token = ApnsToken("ab".repeat(32), "sandbox")

    private suspend fun two() {
        profiles.save(Profile("p1", "Home", serverUrl = "https://a.example"), "sbmcp_a")
        profiles.save(Profile("p2", "Work", serverUrl = "https://b.example"), "sbmcp_b")
    }

    @Test fun registersOnEveryProfileWithThePlatformFields() = runTest {
        two()
        sync.sync(token)
        assertEquals(listOf("p1", "p2"), registered.map { it.first })
        val b = registered.first().second
        assertEquals(token.hex, b.deviceToken)
        assertEquals("sandbox", b.environment)
        assertEquals("chat", b.app)
        assertEquals("io.github.enricof64.eri.chat.ios", b.bundleId)
        assertEquals("iphone-1", b.deviceId)
        assertEquals("it", b.locale)
    }

    @Test fun registersOnlyOnceUntilTheTokenOrEnvironmentChanges() = runTest {
        two()
        sync.sync(token)
        sync.sync(token)
        assertEquals(2, registered.size)
        sync.sync(token.copy(hex = "cd".repeat(32)))
        assertEquals(4, registered.size)
        sync.sync(token.copy(hex = "cd".repeat(32), environment = "production"))
        assertEquals(6, registered.size)
    }

    @Test fun aNewProfileGetsTheTokenOthersKeepTheirs() = runTest {
        profiles.save(Profile("p1", "Home", serverUrl = "https://a.example"), "sbmcp_a")
        sync.sync(token)
        profiles.save(Profile("p2", "Work", serverUrl = "https://b.example"), "sbmcp_b")
        sync.sync(token)
        assertEquals(listOf("p1", "p2"), registered.map { it.first })
    }

    @Test fun aFailingServerIsRetriedNextTimeAndDoesNotStopTheOthers() = runTest {
        two()
        failing = setOf("p1")
        sync.sync(token)
        assertEquals(listOf("p2"), registered.map { it.first })
        assertTrue(sync.lastError.value != null)
        failing = emptySet()
        sync.sync(token)
        assertEquals(listOf("p2", "p1"), registered.map { it.first })
        assertNull(sync.lastError.value)
    }

    @Test fun noOrBrokenTokenDoesNothing() = runTest {
        two()
        sync.sync(null)
        sync.sync(ApnsToken("zz", "sandbox"))
        sync.sync(ApnsToken("ab".repeat(32), "staging"))
        assertTrue(registered.isEmpty())
        assertFalse(ApnsToken("AB".repeat(32), "sandbox").valid)   // the system gives lowercase hex
    }

    @Test fun unregisterSendsTheDeviceAndForgetsTheRecord() = runTest {
        two()
        sync.sync(token)
        sync.unregister(profiles.state.value.profiles.first(), token)
        assertEquals("p1", unregistered.single().first)
        assertEquals(token.hex, unregistered.single().second.deviceToken)
        assertEquals("chat", unregistered.single().second.app)
        sync.sync(token)                                             // registered again from scratch
        assertEquals(3, registered.size)
    }

    @Test fun unregisterToleratesAnUnreachableServer() = runTest {
        two()
        failing = setOf("p1")
        sync.unregister(profiles.state.value.profiles.first(), token)
        assertEquals(1, unregistered.size)
    }

    @Test fun logoutUnregistersBeforeTheTokenIsGone() = runTest {
        two()
        sync.sync(token)
        var tokenAtCall: String? = "unset"
        val accounts = AccountManager(profiles, { _, _ -> Me(userId = "x", displayName = "X") }, beforeLogout = { p ->
            tokenAtCall = profiles.token(p.id)
            sync.unregister(p, token)
        })
        accounts.logout("p1")
        assertEquals("sbmcp_a", tokenAtCall)                         // the server still accepted the call
        assertEquals(listOf("p1"), unregistered.map { it.first })
        assertEquals(listOf("p2"), profiles.state.value.profiles.map { it.id })
    }

    @Test fun logoutSucceedsEvenIfTheHookFails() = runTest {
        two()
        val accounts = AccountManager(profiles, { _, _ -> Me(userId = "x", displayName = "X") }, beforeLogout = { error("boom") })
        accounts.logout("p1")
        assertEquals(listOf("p2"), profiles.state.value.profiles.map { it.id })
    }

    // ── tapped notification links ─────────────────────────────────────────

    @Test fun onlyBrainLinksArePosted() {
        PushLinkInbox.take(0)
        PushLinkInbox.post("https://evil.example", 0)
        assertNull(PushLinkInbox.pending.value)
        PushLinkInbox.post("brain://chat/abc", 1_000)
        assertEquals("brain://chat/abc", PushLinkInbox.pending.value)
        assertEquals("brain://chat/abc", PushLinkInbox.take(2_000))
        assertNull(PushLinkInbox.take(2_001))
    }

    @Test fun anOldLinkIsDropped() {
        PushLinkInbox.post("brain://today", 0)
        assertNull(PushLinkInbox.take(PushLinkInbox.MAX_AGE_MS + 1))
    }
}
