// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chatui

import io.github.enricof64.eri.shared.history.AgentFilter
import io.github.enricof64.eri.shared.history.ChatCategory
import io.github.enricof64.eri.shared.history.ConversationScope
import io.github.enricof64.eri.shared.history.HistoryConversation
import io.github.enricof64.eri.shared.net.ConversationQuery
import io.github.enricof64.eri.shared.profile.KeyValueStorage

/**
 * Everything that narrows the chat list (SPEC §390): the All / Chat / Voice / Code segment, whose chats (mine / shared)
 * and one of the categories the segment has no room for (WhatsApp, secretary, API, imported). Pure, so it is unit-tested.
 */
data class ChatListView(
    val filter: ChatListFilter = ChatListFilter.ALL,
    val scope: ConversationScope = ConversationScope.ALL,
    /** One of [EXTRA_CATEGORIES]; replaces the segment's category when set. */
    val category: ChatCategory? = null,
    /** SPEC §432: only the chats held with these agents (the assistant is [AgentFilter.ASSISTANT]); empty = every chat. */
    val agents: Set<String> = emptySet(),
) {
    /** Nothing beyond the plain segment: the backend can answer with the calls it had before. */
    val isPlain: Boolean get() = scope == ConversationScope.ALL && category == null && agents.isEmpty()

    /** The list of every space can answer this view: the agent filter travels with it, whose chats and a category do not (§78). */
    val acrossSpaces: Boolean get() = scope == ConversationScope.ALL && category == null

    /** Anything is narrowing the list besides the segment (the filter button shows it). */
    val narrowed: Boolean get() = !isPlain

    fun query(q: String?, limit: Int = 50): ConversationQuery {
        val base = filter.query(q, limit)
        val withCategory = if (category == null) base else base.copy(categories = setOf(category), voice = false)
        return withCategory.copy(scope = scope, agents = agents)
    }

    companion object {
        /** The categories the segment does not carry, in the order of the chips. */
        val EXTRA_CATEGORIES = listOf(ChatCategory.WHATSAPP, ChatCategory.SECRETARY, ChatCategory.API, ChatCategory.IMPORTED)
    }
}

/** The list cut in the two sections of Android's drawer: pinned on top, the rest as «Recent». */
data class ChatListSections(val pinned: List<HistoryConversation>, val recent: List<HistoryConversation>) {
    /** Sections are drawn only when something is pinned (a plain list needs no headings). */
    val titled: Boolean get() = pinned.isNotEmpty()

    companion object {
        /** While searching the order is the server's relevance: no sections. */
        fun of(items: List<HistoryConversation>, searching: Boolean): ChatListSections =
            if (searching) ChatListSections(emptyList(), items)
            else ChatListSections(items.filter { it.pinned }, items.filterNot { it.pinned })
    }
}

/** Last-seen time per chat, for the «unread» dot; lives on the device. */
interface ChatSeenStore {
    /** Seconds since the epoch: chats not updated after it count as seen (so an upgrade does not light every row). */
    val baseline: Double
    fun all(): Map<String, Double>
    fun markSeen(id: String, at: Double)
}

class MemoryChatSeenStore(override val baseline: Double = 0.0) : ChatSeenStore {
    private val seen = HashMap<String, Double>()
    override fun all(): Map<String, Double> = HashMap(seen)
    override fun markSeen(id: String, at: Double) { seen[id] = maxOf(at, seen[id] ?: 0.0) }
}

/** The same in the app's key-value storage (UserDefaults on iOS); the baseline is the first time it was asked for. */
class KeyValueChatSeenStore(private val storage: KeyValueStorage, now: () -> Double) : ChatSeenStore {
    override val baseline: Double = storage.getString(BASELINE)?.toDoubleOrNull()
        ?: now().also { storage.putString(BASELINE, it.toString()) }

    override fun all(): Map<String, Double> {
        val ids = storage.getString(INDEX)?.split('\n')?.filter { it.isNotBlank() }.orEmpty()
        return ids.mapNotNull { id -> storage.getString(KEY + id)?.toDoubleOrNull()?.let { id to it } }.toMap()
    }

    override fun markSeen(id: String, at: Double) {
        val cur = storage.getString(KEY + id)?.toDoubleOrNull() ?: 0.0
        if (at <= cur) return
        storage.putString(KEY + id, at.toString())
        val ids = storage.getString(INDEX)?.split('\n')?.filter { it.isNotBlank() }.orEmpty()
        if (id !in ids) storage.putString(INDEX, (ids + id).takeLast(MAX_KEPT).joinToString("\n"))
    }

    private companion object {
        const val KEY = "eri.chat.seen."
        const val INDEX = "eri.chat.seen.index"
        const val BASELINE = "eri.chat.seen.baseline"
        const val MAX_KEPT = 300
    }
}

object ChatUnread {
    /** [c] changed after it was last seen, and is neither the open one nor running (that one has its own dot). */
    fun isUnread(c: HistoryConversation, seen: Map<String, Double>, baseline: Double, openId: String?): Boolean =
        c.id != openId && !c.running && io.github.enricof64.eri.shared.history.SeenRule.isUnread(c.updatedAt, seen[c.id], c.seenAt, baseline)
}
