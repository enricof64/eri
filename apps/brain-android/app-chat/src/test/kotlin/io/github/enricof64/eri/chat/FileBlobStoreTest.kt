// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.data.BlobChatCache
import io.github.enricof64.eri.chat.data.FileBlobStore
import io.github.enricof64.eri.shared.history.ConversationListPage
import io.github.enricof64.eri.shared.history.ConversationPage
import io.github.enricof64.eri.shared.history.HistoryConversation
import io.github.enricof64.eri.shared.history.HistoryMessage
import io.github.enricof64.eri.shared.model.BrainJson
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.test.runTest
import java.io.File
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull
import kotlin.test.assertTrue

/**
 * The offline chat copy used to be `FileChatCache` (plain files, no index). It is now [BlobChatCache] over [FileBlobStore]:
 * what is already on a user's phone must still be read, pruned and cleared.
 */
class FileBlobStoreTest {
    private fun dir(): File = kotlin.io.path.createTempDirectory("chat-cache").toFile().also { it.deleteOnExit() }
    private fun page(id: String) = ConversationPage(HistoryConversation(id = id, title = "t $id"), listOf(HistoryMessage(id = "$id-1", seq = 1, role = "user", content = "hi $id")))

    /** Exactly what the old `FileChatCache` wrote. */
    private fun oldWrite(dir: File, name: String, text: String, age: Long) {
        File(dir, name).apply { writeText(text); setLastModified(System.currentTimeMillis() - age) }
    }

    @Test fun readsTheOldFormatAndKeepsTheNewestWhenPruning() = runTest {
        val d = dir()
        oldWrite(d, "conv-old1.json", BrainJson.encodeToString(ConversationPage.serializer(), page("old1")), 30_000)
        oldWrite(d, "conv-old2.json", BrainJson.encodeToString(ConversationPage.serializer(), page("old2")), 20_000)
        oldWrite(d, "list-all.json", BrainJson.encodeToString(ConversationListPage.serializer(), ConversationListPage(listOf(HistoryConversation(id = "old1", title = "A")))), 10_000)
        File(d, "spaces/s1").mkdirs()
        oldWrite(File(d, "spaces/s1"), "conv-w.json", BrainJson.encodeToString(ConversationPage.serializer(), page("w")), 0)

        val c = BlobChatCache(FileBlobStore(d, Dispatchers.Unconfined), maxConversations = 2)
        assertEquals("hi old1", c.loadPage("old1")?.messages?.single()?.content)
        assertEquals(listOf("old1"), c.loadList("all")?.results?.map { it.id })
        c.savePage(page("new"))
        assertNull(c.loadPage("old1"), "the oldest old file is pruned")
        assertEquals("old2", c.loadPage("old2")?.conversation?.id)
        assertEquals("new", c.loadPage("new")?.conversation?.id)
        assertTrue(File(d, "spaces/s1/conv-w.json").isFile, "a work space's own cache is a different store")
    }

    @Test fun clearEmptiesTheFolderButNotTheSubfolders() = runTest {
        val d = dir()
        oldWrite(d, "conv-a.json", BrainJson.encodeToString(ConversationPage.serializer(), page("a")), 0)
        oldWrite(d, "list-all.json", "{}", 0)
        File(d, "spaces/s1").mkdirs()
        oldWrite(File(d, "spaces/s1"), "conv-w.json", "{}", 0)
        val c = BlobChatCache(FileBlobStore(d, Dispatchers.Unconfined))
        c.savePage(page("b"))
        c.clear()
        assertEquals(emptyList(), d.listFiles()!!.filter { it.isFile }.map { it.name })
        assertTrue(File(d, "spaces/s1/conv-w.json").isFile)
    }

    @Test fun aBrokenFileIsAMissAndNoTempFileIsLeft() = runTest {
        val d = dir()
        File(d, "conv-x.json").writeText("{broken")
        val c = BlobChatCache(FileBlobStore(d, Dispatchers.Unconfined))
        assertNull(c.loadPage("x"))
        c.savePage(page("y"))
        assertTrue(d.listFiles()!!.none { it.name.endsWith(".tmp") })
    }
}
