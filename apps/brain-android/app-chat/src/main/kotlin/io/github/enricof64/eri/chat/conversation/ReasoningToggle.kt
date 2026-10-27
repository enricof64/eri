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
    /** The reasoning level chosen for [conversationId], null if never set. */
    fun level(conversationId: String): String? = null
    /** Store the reasoning level chosen for the conversation. */
    fun setLevel(conversationId: String, level: String) {}
}

/** Process-only store (tests, previews). */
class MemoryReasoningStore : ReasoningStore {
    private val map = LinkedHashMap<String, Boolean>()
    private val levels = LinkedHashMap<String, String>()
    override fun get(conversationId: String): Boolean? = map[conversationId]
    override fun set(conversationId: String, on: Boolean) { map[conversationId] = on }
    override fun level(conversationId: String): String? = levels[conversationId]
    override fun setLevel(conversationId: String, level: String) { levels[conversationId] = level }
}

object ReasoningToggle {
    /**
     * Whether the toggle starts ON when [conversation] is opened: the choice
     * stored for it if any; otherwise ON only for a plain-assistant chat whose
     * last turn ran on [reasoningModel] — the chats of the old «ERI · Reason»
     * selector entry. Without a conversation (a new chat) it starts OFF.
     */
    fun initial(conversation: HistoryConversation?, stored: Boolean?, reasoningModel: String?, supported: Boolean = reasoningModel != null): Boolean {
        if (!supported || conversation == null) return false
        stored?.let { return it }
        return reasoningModel != null && conversation.agentId == null && conversation.model == reasoningModel
    }
}
