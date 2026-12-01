// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui.offline

import io.github.enricof64.eri.chatui.ChatBackend
import io.github.enricof64.eri.shared.history.ConversationCreate
import io.github.enricof64.eri.shared.history.ConversationPage
import io.github.enricof64.eri.shared.history.HistoryConversation
import io.github.enricof64.eri.shared.history.HistoryMessage
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.model.ServerMessage
import io.github.enricof64.eri.shared.net.AssistFrame
import io.github.enricof64.eri.shared.net.AssistTransport
import io.github.enricof64.eri.shared.net.BrainApiException
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.receiveAsFlow

/** A server that counts what it is sent. Not a duplicate-aware one on purpose: any second `text` shows up in [texts]. */
class FakeServer : ChatBackend {
    enum class Mode { ANSWER, CLOSE_WITHOUT_STORING, REFUSE }

    var reachable = true
    var mode = Mode.ANSWER
    var refuseCode = "history.read_only"
    val texts = mutableListOf<ClientMessage.Text>()
    var connects = 0
    var creates = 0
    val chats = linkedMapOf<String, HistoryConversation>()
    val messages = mutableMapOf<String, MutableList<HistoryMessage>>()

    fun chat(id: String, title: String = id, history: List<Pair<String, String>> = emptyList()) {
        chats[id] = HistoryConversation(id = id, title = title, preview = history.lastOrNull()?.second.orEmpty())
        messages[id] = history.mapIndexed { i, (role, text) -> HistoryMessage(id = "$id-$i", seq = i + 1, role = role, content = text) }.toMutableList()
    }

    private fun gone(): Nothing = throw BrainApiException(0, "network", "no route")

    override suspend fun conversations(): List<HistoryConversation> = if (reachable) chats.values.toList() else gone()
    override suspend fun page(id: String): ConversationPage {
        if (!reachable) gone()
        val c = chats[id] ?: throw BrainApiException(404, "not_found", "no such chat")
        return ConversationPage(c, messages[id].orEmpty().toList())
    }
    override suspend fun create(): HistoryConversation = create(ConversationCreate())
    override suspend fun create(body: ConversationCreate): HistoryConversation {
        if (!reachable) gone()
        creates++
        val id = "new-$creates"
        chat(id, title = "")
        return chats.getValue(id)
    }

    override suspend fun connect(hello: ClientMessage.Hello): AssistTransport {
        if (!reachable) gone()
        connects++
        return Transport()
    }

    private inner class Transport : AssistTransport {
        private val channel = Channel<AssistFrame>(Channel.UNLIMITED)
        override val incoming: Flow<AssistFrame> = channel.receiveAsFlow()

        override suspend fun send(message: ClientMessage) {
            if (message !is ClientMessage.Text) return
            texts += message
            val cid = message.conversationId ?: "?"
            when (mode) {
                Mode.ANSWER -> {
                    val list = messages.getOrPut(cid) { mutableListOf() }
                    val n = list.size
                    list += HistoryMessage(id = "$cid-$n", seq = n + 1, role = "user", content = message.text)
                    list += HistoryMessage(id = "$cid-${n + 1}", seq = n + 2, role = "assistant", content = "answer to ${message.text}")
                    channel.send(AssistFrame.Message(ServerMessage.Done(message.turnId, conversationId = cid, messageId = "a-${message.turnId}")))
                }
                Mode.CLOSE_WITHOUT_STORING -> channel.close()
                Mode.REFUSE -> channel.send(AssistFrame.Message(ServerMessage.Error(message.turnId, refuseCode, "no")))
            }
        }

        override suspend fun sendAudio(pcm: ByteArray) = Unit
        override suspend fun close() { channel.close() }
    }

    override suspend fun search(query: String): List<HistoryConversation> = conversations().filter { it.title.contains(query, true) }
}
