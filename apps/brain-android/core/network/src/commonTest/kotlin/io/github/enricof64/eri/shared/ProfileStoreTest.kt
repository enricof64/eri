// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.profile.InMemoryKeyValueStorage
import io.github.enricof64.eri.shared.profile.InMemorySecretStorage
import io.github.enricof64.eri.shared.profile.PersistentProfileStore
import io.github.enricof64.eri.shared.profile.Profile
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

class ProfileStoreTest {

    @Test fun tokensNeverLandInPlainStorage() = runTest {
        val kv = InMemoryKeyValueStorage(); val sec = InMemorySecretStorage()
        val store = PersistentProfileStore(kv, sec)
        store.save(Profile("p1", "Alice"), "sbmcp_segreto")
        assertFalse(kv.getString("profiles.v1")!!.contains("sbmcp_segreto"))
        assertEquals("sbmcp_segreto", store.token("p1"))
    }

    @Test fun anUnreadableProfileListIsKeptAsideBeforeTheNextSaveOverwritesIt() = runTest {
        val kv = InMemoryKeyValueStorage(); val sec = InMemorySecretStorage()
        kv.putString("profiles.v1", "{not json")
        val store = PersistentProfileStore(kv, sec)
        assertTrue(store.state.value.profiles.isEmpty())
        store.save(Profile("p1", "Alice"), "t1")
        assertEquals("{not json", kv.getString("profiles.v1.unreadable"))
        assertEquals("Alice", PersistentProfileStore(kv, sec).state.value.profiles.single().name)
    }

    @Test fun firstProfileBecomesActiveAndSurvivesReload() = runTest {
        val kv = InMemoryKeyValueStorage(); val sec = InMemorySecretStorage()
        val store = PersistentProfileStore(kv, sec)
        store.save(Profile("p1", "Alice"), "t1")
        store.save(Profile("p2", "Bob"), "t2")
        assertEquals("p1", store.state.value.activeId)
        store.setActive("p2")
        val reloaded = PersistentProfileStore(kv, sec)
        assertEquals("Bob", reloaded.state.value.active!!.name)
        assertEquals(2, reloaded.state.value.profiles.size)
        assertEquals("t2", reloaded.token("p2"))
    }

    @Test fun tokenRevisionBumpsOnlyWhenATokenIsStored() = runTest {
        val store = PersistentProfileStore(InMemoryKeyValueStorage(), InMemorySecretStorage())
        store.save(Profile("p1", "Alice"), "t1")
        val r1 = store.state.value.tokenRevision
        store.save(Profile("p1", "Alice F."), null)          // rename: same token
        assertEquals(r1, store.state.value.tokenRevision)
        store.save(Profile("p1", "Alice F."), "t2")          // «Cambia token»
        assertEquals(r1 + 1, store.state.value.tokenRevision)
        store.setActive("p1")
        assertEquals(r1 + 1, store.state.value.tokenRevision)
    }

    @Test fun updateWithoutTokenKeepsToken() = runTest {
        val store = PersistentProfileStore(InMemoryKeyValueStorage(), InMemorySecretStorage())
        store.save(Profile("p1", "Alice"), "t1")
        store.save(Profile("p1", "Alice F.", userId = "alice"), null)
        assertEquals("Alice F.", store.state.value.active!!.name)
        assertEquals("t1", store.token("p1"))
        assertEquals(1, store.state.value.profiles.size)
    }

    @Test fun removeDeletesTokenAndMovesActive() = runTest {
        val sec = InMemorySecretStorage()
        val store = PersistentProfileStore(InMemoryKeyValueStorage(), sec)
        store.save(Profile("p1", "Alice"), "t1")
        store.save(Profile("p2", "Bob"), "t2")
        store.remove("p1")
        assertNull(store.token("p1"))
        assertEquals("p2", store.state.value.activeId)
        store.remove("p2")
        assertNull(store.state.value.active)
        assertTrue(sec.map.isEmpty())
    }

    @Test fun setActiveIgnoresUnknownId() = runTest {
        val store = PersistentProfileStore(InMemoryKeyValueStorage(), InMemorySecretStorage())
        store.save(Profile("p1", "Alice"), "t1")
        store.setActive("nope")
        assertEquals("p1", store.state.value.activeId)
    }

    @Test fun initials() {
        assertEquals("EF", Profile("x", "Emma Fontana").initials)
        assertEquals("B", Profile("x", "bob").initials)
        assertEquals("EF", Profile("x", "boh", displayName = "Emma Fontana").initials)
    }

    @Test fun corruptStorageStartsEmpty() {
        val kv = InMemoryKeyValueStorage().apply { putString("profiles.v1", "{rotto") }
        assertTrue(PersistentProfileStore(kv, InMemorySecretStorage()).state.value.profiles.isEmpty())
    }
}
