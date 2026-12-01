// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.notes

import io.github.enricof64.eri.notes.sync.ApiNotesRemote
import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.net.brainHttpClient
import io.github.enricof64.eri.shared.profile.InMemoryKeyValueStorage
import io.github.enricof64.eri.shared.profile.InMemorySecretStorage
import io.github.enricof64.eri.shared.profile.PersistentProfileStore
import io.github.enricof64.eri.shared.profile.Profile
import io.ktor.client.engine.mock.MockEngine
import io.ktor.client.engine.mock.respond
import io.ktor.http.HttpHeaders
import io.ktor.http.HttpStatusCode
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertTrue

/**
 * One profile's notes database syncs with THAT profile's server and token,
 * whichever profile is active (report-2 #1): switching from Alice to Bob in
 * the middle of a sync must not send Alice's notes as Bob.
 */
class NotesRemoteProfileTest {
    private val alice = Profile("p-alice", "Alice", serverUrl = "https://alice.example", userId = "alice")
    private val bob = Profile("p-bob", "Bob", serverUrl = "https://bob.example", userId = "bob")

    @Test fun aProfilesSyncKeepsItsOwnServerAfterASwitch() = runTest {
        val store = PersistentProfileStore(InMemoryKeyValueStorage(), InMemorySecretStorage())
        store.save(alice, "sbmcp_alice_token")
        store.save(bob, "sbmcp_bob_token")
        store.setActive(alice.id)
        val seen = mutableListOf<String>()
        val http = brainHttpClient(MockEngine { req ->
            seen += "${req.url.host} ${req.headers[HttpHeaders.Authorization]}"
            respond("", HttpStatusCode.NotModified)
        })
        val remote = ApiNotesRemote(BrainRepository(store, http), alice.id)
        remote.list(null, "etag")
        store.setActive(bob.id)                      // the person switches profile mid-sync
        remote.list(null, "etag")
        assertEquals(List(2) { "alice.example Bearer sbmcp_alice_token" }, seen)
        store.remove(alice.id)                       // logged out: the work stops, as offline
        val e = assertFailsWith<BrainApiException> { remote.list(null, "etag") }
        assertTrue(e.isNetwork, "a removed profile stops the sync without touching the queue")
        assertEquals(2, seen.size)
    }
}
