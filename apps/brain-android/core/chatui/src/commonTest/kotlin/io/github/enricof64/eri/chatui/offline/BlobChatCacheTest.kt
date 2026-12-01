// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui.offline

import io.github.enricof64.eri.chat.data.BlobChatCache
import io.github.enricof64.eri.chat.data.InMemoryBlobStore
import io.github.enricof64.eri.shared.history.ConversationListPage
import io.github.enricof64.eri.shared.history.ConversationPage
import io.github.enricof64.eri.shared.history.HistoryConversation
import io.github.enricof64.eri.shared.history.HistoryMessage
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue

class BlobChatCacheTest {
    private fun page(id: String) = ConversationPage(HistoryConversation(id = id, title = "t $id"), listOf(HistoryMessage(id = "$id-1", seq = 1, role = "user", content = "hi $id")))

    @Test fun listAndPageComeBack() = runTest {
        val c = BlobChatCache(InMemoryBlobStore())
        c.saveList("all", ConversationListPage(listOf(HistoryConversation(id = "a", title = "A"))))
        c.savePage(page("a"))
        assertEquals(listOf("a"), c.loadList("all")?.results?.map { it.id })
        assertEquals("hi a", c.loadPage("a")?.messages?.single()?.content)
        assertNull(c.loadList("voice"))
        assertNull(c.loadPage("zzz"))
    }

    @Test fun keepsOnlyTheMostRecentChats() = runTest {
        val store = InMemoryBlobStore()
        val c = BlobChatCache(store, maxConversations = 2)
        c.savePage(page("a")); c.savePage(page("b")); c.savePage(page("c"))
        assertNull(c.loadPage("a"), "the oldest went")
        assertEquals("b", c.loadPage("b")?.conversation?.id)
        assertEquals("c", c.loadPage("c")?.conversation?.id)
        c.savePage(page("b")); c.savePage(page("d"))   // b is fresh again: c goes
        assertNull(c.loadPage("c"))
        assertEquals("b", c.loadPage("b")?.conversation?.id)
    }

    @Test fun anUnreadableBlobIsAMissNotAnError() = runTest {
        val store = InMemoryBlobStore()
        val c = BlobChatCache(store)
        store.write("conv-a.json", "{broken")
        store.write("list-all.json", "nope")
        assertNull(c.loadPage("a"))
        assertNull(c.loadList("all"))
    }

    @Test fun removeAndClear() = runTest {
        val store = InMemoryBlobStore()
        val c = BlobChatCache(store)
        c.savePage(page("a")); c.savePage(page("b")); c.saveList("all", ConversationListPage())
        c.remove("a")
        assertNull(c.loadPage("a"))
        c.clear()
        assertNull(c.loadPage("b"))
        assertNull(c.loadList("all"))
        assertTrue(store.blobs.isEmpty(), "nothing of the person's chats is left: ${store.blobs.keys}")
    }

    @Test fun readOnlyAndCategorySurviveTheRoundTrip() = runTest {
        val c = BlobChatCache(InMemoryBlobStore())
        c.savePage(ConversationPage(HistoryConversation(id = "r", title = "R", readOnly = true), emptyList()))
        c.savePage(page("w"))
        assertTrue(c.loadPage("r")?.conversation?.readOnly == true)
        assertTrue(c.loadPage("w")?.conversation?.readOnly == false)
    }

    /** Files an older app version left (same names and JSON, no `index.json`): a [BlobStore] that lists them, newest first. */
    private class LegacyStore : io.github.enricof64.eri.chat.data.BlobStore {
        val blobs = linkedMapOf<String, String>()   // oldest first
        override suspend fun read(name: String) = blobs[name]
        override suspend fun write(name: String, text: String) { blobs.remove(name); blobs[name] = text }
        override suspend fun delete(name: String) { blobs.remove(name) }
        override suspend fun names() = blobs.keys.reversed()
    }

    private fun json(p: ConversationPage) = io.github.enricof64.eri.shared.model.BrainJson.encodeToString(ConversationPage.serializer(), p)

    @Test fun chatsCachedByAnOlderVersionAreStillThereAndGetPruned() = runTest {
        val store = LegacyStore()
        store.blobs["conv-a.json"] = json(page("a"))
        store.blobs["conv-b.json"] = json(page("b"))
        store.blobs["list-all.json"] = io.github.enricof64.eri.shared.model.BrainJson.encodeToString(
            ConversationListPage.serializer(), ConversationListPage(listOf(HistoryConversation(id = "a", title = "A"))))
        val c = BlobChatCache(store, maxConversations = 2)
        assertEquals("hi a", c.loadPage("a")?.messages?.single()?.content, "read straight from the old file")
        assertEquals(listOf("a"), c.loadList("all")?.results?.map { it.id })
        c.savePage(page("c"))          // adopts a, b (b newer); keeps the 2 newest: c, b
        assertNull(c.loadPage("a"), "the oldest old file is pruned like any other")
        assertEquals("b", c.loadPage("b")?.conversation?.id)
        assertEquals("c", c.loadPage("c")?.conversation?.id)
        assertNotNull(store.blobs["index.json"])
    }

    @Test fun clearAlsoRemovesOldFilesNobodyIndexed() = runTest {
        val store = LegacyStore()
        store.blobs["conv-a.json"] = json(page("a"))
        store.blobs["list-all.json"] = "{}"
        BlobChatCache(store).clear()
        assertTrue(store.blobs.isEmpty(), store.blobs.keys.toString())
    }
}
