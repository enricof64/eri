package io.github.enricof64.eri.chat.data

import io.github.enricof64.eri.shared.history.ConversationListPage
import io.github.enricof64.eri.shared.history.ConversationPage
import io.github.enricof64.eri.shared.model.BrainJson
import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.io.File

/**
 * Read-only offline copy of the last conversations: the list and the last page
 * of each recently opened conversation. Shown when the server cannot be reached;
 * never written to while offline, never used to send anything.
 */
interface ChatCache {
    suspend fun saveList(key: String, page: ConversationListPage)
    suspend fun loadList(key: String): ConversationListPage?
    suspend fun savePage(page: ConversationPage)
    suspend fun loadPage(conversationId: String): ConversationPage?
    suspend fun remove(conversationId: String)
    suspend fun clear()
}

/**
 * Plain JSON files in the app's private storage, one directory per profile,
 * all I/O on [io]. Keeps the [maxConversations] most recently saved pages.
 */
class FileChatCache(
    private val dir: File,
    private val maxConversations: Int = 30,
    private val io: CoroutineDispatcher = Dispatchers.IO,
) : ChatCache {

    private fun listFile(key: String) = File(dir, "list-${safe(key)}.json")
    private fun pageFile(id: String) = File(dir, "conv-${safe(id)}.json")

    override suspend fun saveList(key: String, page: ConversationListPage) = withContext(io) {
        write(listFile(key), BrainJson.encodeToString(ConversationListPage.serializer(), page))
    }

    override suspend fun loadList(key: String): ConversationListPage? = withContext(io) {
        read(listFile(key))?.let { runCatching { BrainJson.decodeFromString(ConversationListPage.serializer(), it) }.getOrNull() }
    }

    override suspend fun savePage(page: ConversationPage) = withContext(io) {
        write(pageFile(page.conversation.id), BrainJson.encodeToString(ConversationPage.serializer(), page))
        prune()
    }

    override suspend fun loadPage(conversationId: String): ConversationPage? = withContext(io) {
        read(pageFile(conversationId))?.let { runCatching { BrainJson.decodeFromString(ConversationPage.serializer(), it) }.getOrNull() }
    }

    override suspend fun remove(conversationId: String) = withContext(io) { pageFile(conversationId).delete(); Unit }

    override suspend fun clear() = withContext(io) { dir.listFiles()?.forEach { it.delete() }; Unit }

    private fun prune() {
        val pages = dir.listFiles { f -> f.name.startsWith("conv-") }?.sortedByDescending { it.lastModified() } ?: return
        pages.drop(maxConversations).forEach { it.delete() }
    }

    private fun write(f: File, text: String) {
        dir.mkdirs()
        val tmp = File(dir, f.name + ".tmp")
        tmp.writeText(text)
        if (!tmp.renameTo(f)) { f.delete(); tmp.renameTo(f) }
    }

    private fun read(f: File): String? = if (f.isFile) runCatching { f.readText() }.getOrNull() else null

    private fun safe(s: String) = s.replace(Regex("[^A-Za-z0-9._-]"), "_").take(80)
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
