// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.tasks

import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.net.brainHttpClient
import io.github.enricof64.eri.shared.profile.InMemoryKeyValueStorage
import io.github.enricof64.eri.shared.profile.InMemorySecretStorage
import io.github.enricof64.eri.shared.profile.PersistentProfileStore
import io.github.enricof64.eri.shared.profile.Profile
import io.github.enricof64.eri.tasks.sync.ApiTasksRemote
import io.ktor.client.engine.mock.MockEngine
import io.ktor.client.engine.mock.respond
import io.ktor.http.HttpHeaders
import io.ktor.http.headersOf
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertTrue

/** One profile's tasks database syncs with THAT profile only (report-2 #1). */
class TasksRemoteProfileTest {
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
            respond("{}", headers = headersOf(HttpHeaders.ContentType, "application/json"))
        })
        val remote = ApiTasksRemote.of(BrainRepository(store, http), http, alice.id)
        remote.sync(emptyMap())
        store.setActive(bob.id)
        remote.sync(emptyMap())
        assertEquals(List(2) { "alice.example Bearer sbmcp_alice_token" }, seen)
        store.remove(alice.id)
        val e = assertFailsWith<BrainApiException> { remote.sync(emptyMap()) }
        assertTrue(e.isNetwork)
        assertEquals(2, seen.size)
    }
}
