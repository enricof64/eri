package io.github.enricof64.eri.chat.conversation

import io.github.enricof64.eri.shared.history.HistoryConversation

/**
 * The «Reason» toggle above the composer, remembered per conversation on the
 * device. It applies to whoever answers (the assistant or a custom agent): on,
 * each turn asks for the reasoning model.
 */
interface ReasoningStore {
    /** The choice made on [conversationId], null if never touched on this device. */
    fun get(conversationId: String): Boolean?
    fun set(conversationId: String, on: Boolean)
}

/** Process-only store (tests, previews). */
class MemoryReasoningStore : ReasoningStore {
    private val map = LinkedHashMap<String, Boolean>()
    override fun get(conversationId: String): Boolean? = map[conversationId]
    override fun set(conversationId: String, on: Boolean) { map[conversationId] = on }
}

object ReasoningToggle {
    /**
     * Whether the toggle starts ON when [conversation] is opened: the choice
     * stored for it if any; otherwise ON only for a plain-assistant chat whose
     * last turn ran on [reasoningModel] — the chats of the old «ERI · Reason»
     * selector entry. Without a conversation (a new chat) it starts OFF.
     */
    fun initial(conversation: HistoryConversation?, stored: Boolean?, reasoningModel: String?): Boolean {
        if (reasoningModel == null || conversation == null) return false
        stored?.let { return it }
        return conversation.agentId == null && conversation.model == reasoningModel
    }
}
