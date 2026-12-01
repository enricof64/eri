// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.assist.local.OfflineQueue
import io.github.enricof64.eri.shared.profile.Profile
import io.github.enricof64.eri.shared.profile.ProfilesState
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

/**
 * Offline requests go to the server with THEIR profile's token, never the
 * active one's (multi-user audit, findings 20/26).
 */
class OfflineQueueBindingTest {
    private val alice = Profile("p-alice", "Alice", userId = "alice")
    private val bob = Profile("p-bob", "Bob", userId = "bob")

    @Test fun eachRequestIsSentWithItsOwnProfile() = runTest {
        val q = OfflineQueue(MemoryKv())
        q.add("spesa di domani", alice.id, null)
        q.add("compleanno di mamma", bob.id, null)
        val sentWith = mutableListOf<Pair<String, String>>()
        val notified = mutableListOf<String>()
        // Bob is active now: Alice's request still goes with Alice.
        val n = q.drainBound(
            ProfilesState(listOf(alice, bob), activeId = bob.id),
            send = { item, owner -> sentWith += item.text to owner.id; "ok" },
            notify = { _, owner, _ -> notified += owner.name },
        )
        assertEquals(2, n)
        assertEquals(listOf("spesa di domani" to alice.id, "compleanno di mamma" to bob.id), sentWith)
        assertEquals(listOf("Alice", "Bob"), notified)
        assertTrue(q.all().isEmpty())
    }

    @Test fun ownerlessOrRemovedProfileRequestsAreDroppedUnsent() = runTest {
        val q = OfflineQueue(MemoryKv())
        q.add("vecchia senza profilo", null, null)
        q.add("di un profilo tolto", "p-removed", null)
        q.add("di Alice", alice.id, null)
        val sent = mutableListOf<String>()
        q.drainBound(ProfilesState(listOf(alice, bob), activeId = bob.id), { item, _ -> sent += item.text; "ok" }, { _, _, _ -> })
        assertEquals(listOf("di Alice"), sent)
        assertTrue(q.all().isEmpty())
    }

    @Test fun ownerlessRequestBelongsToTheSoleProfile() = runTest {
        val q = OfflineQueue(MemoryKv())
        q.add("vecchia senza profilo", null, null)
        val owners = mutableListOf<String>()
        q.drainBound(ProfilesState(listOf(alice)), { _, owner -> owners += owner.id; "ok" }, { _, _, _ -> })
        assertEquals(listOf(alice.id), owners)
    }

    @Test fun removingAProfileEmptiesItsQueue() {
        val q = OfflineQueue(MemoryKv())
        q.add("a", alice.id, null); q.add("b", bob.id, null)
        q.removeProfile(bob.id)
        assertEquals(listOf("a"), q.all().map { it.text })
    }
}
