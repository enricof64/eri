package io.github.enricof64.eri.chat.data

import io.github.enricof64.eri.shared.history.ConversationListPage
import io.github.enricof64.eri.shared.history.ConversationPage
import io.github.enricof64.eri.shared.model.BrainJson
import kotlinx.serialization.builtins.ListSerializer
import kotlinx.serialization.builtins.serializer

/**
 * Read-only offline copy of the last conversations: the list and the last page
 * of each recently opened conversation. Shown when the server cannot be reached;
 * never written to while offline, never used to send anything.
 *
 * Shared by Android (`FileChatCache`, java.io.File, in :app-chat) and iOS Chat ([BlobChatCache] over a [BlobStore]).
 */
interface ChatCache {
    suspend fun saveList(key: String, page: ConversationListPage)
    suspend fun loadList(key: String): ConversationListPage?
    suspend fun savePage(page: ConversationPage)
    suspend fun loadPage(conversationId: String): ConversationPage?
    suspend fun remove(conversationId: String)
    suspend fun clear()
}

/** For tests and previews. */
class InMemoryChatCache : ChatCache {
    val lists = mutableMapOf<String, ConversationListPage>()
    val pages = mutableMapOf<String, ConversationPage>()
    override suspend fun saveList(key: String, page: ConversationListPage) { lists[key] = page }
    override suspend fun loadList(key: String) = lists[key]
    override suspend fun savePage(page: ConversationPage) { pages[page.conversation.id] = page }
    override suspend fun loadPage(conversationId: String) = pages[conversationId]
    override suspend fun remove(conversationId: String) { pages.remove(conversationId) }
    override suspend fun clear() { lists.clear(); pages.clear() }
}

/** Named text blobs of one profile (files on iOS). A write replaces the blob whole, or not at all. */
interface BlobStore {
    suspend fun read(name: String): String?
    suspend fun write(name: String, text: String)
    suspend fun delete(name: String)
}

class InMemoryBlobStore : BlobStore {
    val blobs = linkedMapOf<String, String>()
    override suspend fun read(name: String) = blobs[name]
    override suspend fun write(name: String, text: String) { blobs[name] = text }
    override suspend fun delete(name: String) { blobs.remove(name) }
}

/**
 * [ChatCache] over a [BlobStore]: the list per filter key and the last page of the [maxConversations] most recently
 * saved conversations (an index blob keeps their order, newest first). An unreadable blob is a miss, never an error.
 */
class BlobChatCache(private val store: BlobStore, private val maxConversations: Int = 30) : ChatCache {
    private val indexSer = ListSerializer(String.serializer())

    private fun listName(key: String) = "list-${safe(key)}.json"
    private fun pageName(id: String) = "conv-${safe(id)}.json"

    override suspend fun saveList(key: String, page: ConversationListPage) {
        val name = listName(key)
        store.write(name, BrainJson.encodeToString(ConversationListPage.serializer(), page))
        val known = store.read(LISTS)?.let { runCatching { BrainJson.decodeFromString(indexSer, it) }.getOrNull() } ?: emptyList()
        if (name !in known) store.write(LISTS, BrainJson.encodeToString(indexSer, known + name))
    }

    override suspend fun loadList(key: String): ConversationListPage? =
        store.read(listName(key))?.let { runCatching { BrainJson.decodeFromString(ConversationListPage.serializer(), it) }.getOrNull() }

    override suspend fun savePage(page: ConversationPage) {
        val name = pageName(page.conversation.id)
        store.write(name, BrainJson.encodeToString(ConversationPage.serializer(), page))
        val order = (listOf(name) + index().filter { it != name })
        order.drop(maxConversations).forEach { store.delete(it) }
        store.write(INDEX, BrainJson.encodeToString(indexSer, order.take(maxConversations)))
    }

    override suspend fun loadPage(conversationId: String): ConversationPage? =
        store.read(pageName(conversationId))?.let { runCatching { BrainJson.decodeFromString(ConversationPage.serializer(), it) }.getOrNull() }

    override suspend fun remove(conversationId: String) {
        val name = pageName(conversationId)
        store.delete(name)
        store.write(INDEX, BrainJson.encodeToString(indexSer, index().filter { it != name }))
    }

    override suspend fun clear() {
        index().forEach { store.delete(it) }
        store.delete(INDEX)
        store.read(LISTS)?.let { runCatching { BrainJson.decodeFromString(indexSer, it) }.getOrNull() }?.forEach { store.delete(it) }
        store.delete(LISTS)
    }

    private suspend fun index(): List<String> =
        store.read(INDEX)?.let { runCatching { BrainJson.decodeFromString(indexSer, it) }.getOrNull() } ?: emptyList()

    private fun safe(s: String) = s.replace(Regex("[^A-Za-z0-9._-]"), "_").take(80)

    private companion object { const val INDEX = "index.json"; const val LISTS = "lists.json" }
}

/** The keys the list is cached under (one per view: segment, scope, extra category). */
object ChatCacheKeys {
    fun list(filterName: String) = filterName.lowercase()
}
