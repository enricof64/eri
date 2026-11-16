package io.github.enricof64.eri.chatui

import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.shared.history.ChatCategory
import io.github.enricof64.eri.shared.history.ConversationCreate
import io.github.enricof64.eri.shared.history.ConversationPage
import io.github.enricof64.eri.shared.history.HistoryConversation
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.net.AssistTransport
import io.github.enricof64.eri.shared.net.ConversationQuery

/**
 * What the chat screen needs from the server: the list, one conversation, a new conversation and the
 * Assist socket. An interface so the controller is tested (and the iOS app run for screenshots) with a fake.
 */
interface ChatBackend {
    /** The person's chats, newest first. */
    suspend fun conversations(): List<HistoryConversation>

    /** The chats matching [query] (server-side search on the real backend; a plain title filter by default). */
    suspend fun search(query: String): List<HistoryConversation> =
        conversations().filter { it.title.contains(query, ignoreCase = true) || it.preview.contains(query, ignoreCase = true) }

    /** The newest page of a conversation's active branch. */
    suspend fun page(id: String): ConversationPage

    /** An empty chat to send the first message into. */
    suspend fun create(): HistoryConversation

    /** Opens the Assist WebSocket with [hello] (the chat sends `client = "chat"`). */
    suspend fun connect(hello: ClientMessage.Hello): AssistTransport
}

/** The real backend: the active profile of [repository]. */
class RepositoryChatBackend(private val repository: BrainRepository) : ChatBackend {
    override suspend fun conversations(): List<HistoryConversation> =
        repository.history().conversations(ConversationQuery(categories = setOf(ChatCategory.CHAT), limit = 50)).results

    override suspend fun search(query: String): List<HistoryConversation> =
        repository.history().conversations(ConversationQuery(categories = setOf(ChatCategory.CHAT), q = query, limit = 50)).results

    override suspend fun page(id: String): ConversationPage = repository.history().conversation(id)

    override suspend fun create(): HistoryConversation = repository.history().createConversation(ConversationCreate())

    override suspend fun connect(hello: ClientMessage.Hello): AssistTransport = repository.assistSocket().connect(hello)
}

/**
 * The voice path of the chat: another module implements it (iOS voice mode). The composer shows the
 * microphone button only when a hook is given; [start] is called with the open conversation (null = a new chat).
 */
interface ChatVoiceHook {
    fun start(conversationId: String?)
}
