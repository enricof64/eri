// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui

import io.github.enricof64.eri.shared.history.ConversationPatch
import io.github.enricof64.eri.shared.net.ConversationQuery
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

class BackendHistorySourceTest {
    private val backend = FixtureChatBackend(pieceDelayMs = 0, filters = true)
    private val source = BackendHistorySource(backend)

    @Test fun theListIsTheBackendsList() = runTest {
        val all = source.conversations(ConversationQuery()).results
        assertEquals(backend.conversations(ChatListFilter.ALL).map { it.id }, all.map { it.id })
        assertTrue(all.isNotEmpty())
    }

    @Test fun aSegmentReachesTheBackendAsItsFilter() = runTest {
        val code = source.conversations(ChatListFilter.CODE.query(null)).results
        assertEquals(backend.conversations(ChatListFilter.CODE).map { it.id }, code.map { it.id })
    }

    @Test fun pinnedAndProjectNarrowTheRowsHere() = runTest {
        val pinned = source.conversations(ConversationQuery(pinned = true)).results
        assertTrue(pinned.all { it.pinned })
        val unfiled = source.conversations(ConversationQuery(unfiledOnly = true)).results
        assertTrue(unfiled.all { it.projectId == null })
    }

    @Test fun aConversationAndItsPatchGoThrough() = runTest {
        val plain = BackendHistorySource(FixtureChatBackend(pieceDelayMs = 0))
        val first = plain.conversations(ConversationQuery()).results.first()
        assertEquals(first.id, plain.conversation(first.id, null, 40).conversation.id)
        val renamed = plain.patchConversation(first.id, ConversationPatch(title = "Nuovo titolo"))
        assertEquals("Nuovo titolo", renamed.title)
    }

    @Test fun whatTheBackendDoesNotOfferThrows() = runTest {
        val e = runCatching { source.appendOfflineTurns("c", io.github.enricof64.eri.shared.history.OfflineTurnsRequest(emptyList())) }.exceptionOrNull()
        assertTrue(e is UnsupportedOperationException)
    }
}
