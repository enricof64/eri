// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.net.brainHttpClient
import io.github.enricof64.eri.shared.profile.InMemoryKeyValueStorage
import io.github.enricof64.eri.shared.profile.InMemorySecretStorage
import io.github.enricof64.eri.shared.profile.PersistentProfileStore
import io.github.enricof64.eri.shared.profile.Profile
import io.github.enricof64.eri.shared.profile.ProfileBinding
import io.github.enricof64.eri.shared.profile.ProfilesState
import io.github.enricof64.eri.shared.sections.SectionsRepository
import io.ktor.client.engine.mock.MockEngine
import io.ktor.client.engine.mock.respond
import io.ktor.http.HttpHeaders
import io.ktor.http.headersOf
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertNull

/**
 * Work that belongs to a profile runs with THAT profile, never with the active
 * one by accident (multi-user audit, finding 20): two people's profiles on one
 * phone must never cross.
 */
class ProfileBindingTest {
    private val alice = Profile("p-alice", "Alice", serverUrl = "https://assist.example.com", userId = "alice")
    private val bob = Profile("p-bob", "Bob", serverUrl = "https://assist.example.com", userId = "bob")
    private val both = ProfilesState(listOf(alice, bob), activeId = bob.id)
    private val onlyAlice = ProfilesState(listOf(alice), activeId = alice.id)

    @Test fun exactNeverFallsBackToActive() {
        assertEquals(alice, ProfileBinding.exact(both, alice.id))
        assertNull(ProfileBinding.exact(both, null))
        assertNull(ProfileBinding.exact(both, "p-removed"))
    }

    @Test fun legacyWorkBelongsOnlyToTheSoleProfile() {
        assertEquals(alice, ProfileBinding.ownerOf(onlyAlice, null))
        assertNull(ProfileBinding.ownerOf(both, null), "two profiles: nobody can tell whose it is")
        assertEquals(alice, ProfileBinding.ownerOf(both, alice.id))
        assertNull(ProfileBinding.ownerOf(ProfilesState(), null))
    }

    @Test fun otherAppIsMatchedByUserNotByActiveProfile() {
        // ERI Chat of Bob asks while Alice... or anybody is active: Bob's cache only.
        assertEquals(bob, ProfileBinding.matching(both, "https://assist.example.com/", "Bob"))
        assertEquals(alice, ProfileBinding.matching(both.copy(activeId = bob.id), "https://assist.example.com", "alice"))
        assertNull(ProfileBinding.matching(both, "https://assist.example.com", "assistant"))
        // an older caller sends no owner: only a one-profile phone answers
        assertNull(ProfileBinding.matching(both, null, null))
        assertEquals(alice, ProfileBinding.matching(onlyAlice, null, null))
        // a server without user is not enough
        assertNull(ProfileBinding.matching(onlyAlice, "https://assist.example.com", null))
    }

    @Test fun unverifiedProfilesNeverMatchAUser() {
        val anon = Profile("p-x", "?", userId = null)
        assertNull(ProfileBinding.matching(ProfilesState(listOf(anon)), "https://assist.example.com", "alice"))
    }

    @Test fun sameUserOnTwoServersPrefersTheSameServer() {
        val lan = alice.copy(id = "p-lan", serverUrl = "http://192.168.0.10:8790")
        val st = ProfilesState(listOf(alice, lan))
        assertEquals(lan, ProfileBinding.matching(st, "http://192.168.0.10:8790/", "alice"))
        assertEquals(alice, ProfileBinding.matching(st, "https://assist.example.com", "alice"))
    }

    @Test fun sameUserOnOtherServersOnlyIsAmbiguous() {
        // two independent instances, each with its own «alice»: a third server's
        // alice is neither of them, so nobody's cache is handed out
        val x = alice.copy(id = "p-x", serverUrl = "https://x.example")
        val y = alice.copy(id = "p-y", serverUrl = "https://y.example")
        assertNull(ProfileBinding.matching(ProfilesState(listOf(x, y)), "https://z.example", "alice"))
        assertEquals(y, ProfileBinding.matching(ProfilesState(listOf(x, y)), "https://y.example/", "alice"))
    }

    @Test fun apiForUsesThatProfilesTokenWhateverIsActive() = runTest {
        val store = PersistentProfileStore(InMemoryKeyValueStorage(), InMemorySecretStorage())
        store.save(alice, "sbmcp_alice_token")
        store.save(bob.copy(serverUrl = "https://other.example"), "sbmcp_bob_token")
        store.setActive(bob.id)
        val auth = mutableListOf<String>()
        val http = brainHttpClient(MockEngine { req ->
            auth += req.headers[HttpHeaders.Authorization] + " @" + req.url.host
            respond("""{"user_id":"alice"}""", headers = headersOf(HttpHeaders.ContentType, "application/json"))
        })
        val repo = BrainRepository(store, http)
        repo.apiFor(alice.id).me()
        SectionsRepository(store, http).apiFor(alice.id)   // builds without touching the active one
        assertEquals(listOf("Bearer sbmcp_alice_token @assist.example.com"), auth)
        val e = assertFailsWith<BrainApiException> { repo.apiFor("p-removed") }
        assertEquals("no_profile", e.code)
    }
}
