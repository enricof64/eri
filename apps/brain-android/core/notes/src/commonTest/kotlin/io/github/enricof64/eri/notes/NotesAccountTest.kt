// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.notes

import io.github.enricof64.eri.notes.data.InMemoryNoteStore
import io.github.enricof64.eri.notes.data.LocalNote
import io.github.enricof64.eri.notes.ui.NotesLogoutHooks
import io.github.enricof64.eri.notes.ui.SyncProblem
import io.github.enricof64.eri.shared.notes.NotesStatus
import io.github.enricof64.eri.shared.profile.Profile
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull

class NotesAccountTest {
    private val alice = Profile(id = "p-alice", name = "Alice", serverUrl = "https://eri.example")
    private val bob = Profile(id = "p-bob", name = "Bob", serverUrl = "https://eri.example")

    @Test
    fun `the problem is what the person can act on with the server status first`() {
        assertEquals(SyncProblem.SharedAccount, SyncProblem.of(null, NotesStatus(configured = false, reason = "shared_account")))
        assertEquals(SyncProblem.NotLinked, SyncProblem.of(null, NotesStatus(configured = false, reason = "not_linked")))
        assertEquals(SyncProblem.NotLinked, SyncProblem.of("notes.not_configured", null))
        assertEquals(SyncProblem.Unavailable, SyncProblem.of("notes.unavailable", null))
        assertEquals(SyncProblem.Auth, SyncProblem.of("auth.invalid_token", NotesStatus(configured = true)))
        assertEquals(SyncProblem.Auth, SyncProblem.of("no_token", null))
        assertEquals(SyncProblem.Other("boom"), SyncProblem.of("boom", null))
        assertNull(SyncProblem.of(null, NotesStatus(configured = true)))
        assertNull(SyncProblem.of(null, null))
    }

    @Test
    fun `logging out counts the unsent notes of the open profile and of one that is not open`() = runTest {
        val open = InMemoryNoteStore()
        open.insert(LocalNote(localId = "a", title = "unsent", content = "x", modified = 1, dirty = true, rev = 1))
        open.insert(LocalNote(localId = "b", title = "sent", content = "y", modified = 1, dirty = false, rev = 1))
        val deleted = mutableListOf<String>()
        val hooks = NotesLogoutHooks(
            activeId = { alice.id },
            liveStore = { if (it == alice.id) open else null },
            liveSync = { null },
            unsyncedOnDisk = { if (it == bob.id) 3 else 0 },
            deleteLocal = { deleted += it },
        )
        assertEquals(1, hooks.unsynced(alice))
        assertEquals(3, hooks.unsynced(bob))
        // the sync uses the active profile's token: Bob's cannot be sent from here, the count stays
        assertEquals(3, hooks.syncNow(bob))
        assertFalse(hooks.canKeepLocal)
        hooks.cleanup(bob, keepLocal = false)
        assertEquals(listOf(bob.id), deleted)
    }
}
