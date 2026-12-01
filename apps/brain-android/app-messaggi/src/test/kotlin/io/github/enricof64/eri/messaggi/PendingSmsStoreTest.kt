// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi

import io.github.enricof64.eri.messaggi.data.PendingSmsStore
import io.github.enricof64.eri.messaggi.domain.PendingSms
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

class PendingSmsStoreTest {
    @Test fun addedEntryStartsAsSending() {
        val store = PendingSmsStore()
        store.add("393479752127", "ciao")
        val entry = store.forKey("393479752127").single()
        assertEquals(PendingSms.State.SENDING, entry.state)
        assertEquals("ciao", entry.body)
    }

    @Test fun updateStateChangesOnlyTheMatchingEntry() {
        val store = PendingSmsStore()
        val id1 = store.add("393479752127", "uno")
        val id2 = store.add("393479752127", "due")
        store.updateState("393479752127", id1, PendingSms.State.SENT)
        val entries = store.forKey("393479752127").associateBy { it.localId }
        assertEquals(PendingSms.State.SENT, entries[id1]?.state)
        assertEquals(PendingSms.State.SENDING, entries[id2]?.state)
    }

    @Test fun updateStateOnAnUnknownKeyIsANoOp() {
        val store = PendingSmsStore()
        store.updateState("no-such-key", "no-such-id", PendingSms.State.FAILED)
        assertTrue(store.forKey("no-such-key").isEmpty())
    }

    @Test fun entriesAreIsolatedByKey() {
        val store = PendingSmsStore()
        store.add("111111111", "a")
        store.add("222222222", "b")
        assertEquals(1, store.forKey("111111111").size)
        assertEquals(1, store.forKey("222222222").size)
    }
}
