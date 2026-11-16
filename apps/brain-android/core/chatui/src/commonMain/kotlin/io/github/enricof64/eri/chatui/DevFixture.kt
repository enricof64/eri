package io.github.enricof64.eri.chatui

import io.github.enricof64.eri.shared.history.ConversationPage
import io.github.enricof64.eri.shared.history.HistoryConversation
import io.github.enricof64.eri.shared.history.HistoryMessage
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.model.ServerMessage
import io.github.enricof64.eri.shared.net.AssistFrame
import io.github.enricof64.eri.shared.net.AssistTransport
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.receiveAsFlow

/**
 * A scripted backend for development and tests: three chats, a long Markdown answer streamed in small pieces.
 * No network, no server: the iOS app runs on it with the debug launch argument `-eriDevFixture` (see :app-ios-chat),
 * and the controller tests drive it directly. Everything here is invented sample text.
 */
class FixtureChatBackend(
    /** Pause between streamed pieces; 0 in tests. */
    private val pieceDelayMs: Long = 45,
    private val answer: String = FIXTURE_ANSWER,
) : ChatBackend {

    private val created = mutableListOf<HistoryConversation>()
    /** The turns stored for the chats created here, as the server would keep them. */
    private val stored = mutableMapOf<String, MutableList<HistoryMessage>>()

    override suspend fun conversations(): List<HistoryConversation> = created + FIXTURE_CHATS

    override suspend fun page(id: String): ConversationPage {
        val cv = (created + FIXTURE_CHATS).firstOrNull { it.id == id } ?: HistoryConversation(id = id, title = "Chat")
        val messages = stored[id] ?: when (id) {
            FIXTURE_LONG_CHAT -> listOf(
                HistoryMessage(id = "m1", seq = 1, role = "user", content = "Show me a small Kotlin example, a checklist and a comparison table."),
                HistoryMessage(id = "m2", parentId = "m1", seq = 2, role = "assistant", content = answer),
            )
            else -> listOf(
                HistoryMessage(id = "$id-1", seq = 1, role = "user", content = cv.title),
                HistoryMessage(id = "$id-2", parentId = "$id-1", seq = 2, role = "assistant", content = "Sure. " + cv.preview),
            )
        }
        return ConversationPage(cv, messages)
    }

    override suspend fun create(): HistoryConversation =
        HistoryConversation(id = "fx-new-${created.size + 1}", title = "").also { created.add(0, it) }

    override suspend fun connect(hello: ClientMessage.Hello): AssistTransport = FixtureTransport()

    private fun store(conversationId: String?, text: String) {
        val id = conversationId ?: return
        val turns = stored.getOrPut(id) { mutableListOf() }
        val n = turns.size
        turns += HistoryMessage(id = "$id-$n", parentId = turns.lastOrNull()?.id, seq = n + 1, role = "user", content = text)
        turns += HistoryMessage(id = "$id-${n + 1}", parentId = "$id-$n", seq = n + 2, role = "assistant", content = answer)
        val i = created.indexOfFirst { it.id == id }
        if (i >= 0 && created[i].title.isBlank()) created[i] = created[i].copy(title = text.take(40), preview = answer.take(80))
    }

    private inner class FixtureTransport : AssistTransport {
        private val channel = Channel<AssistFrame>(Channel.UNLIMITED)
        override val incoming: Flow<AssistFrame> = channel.receiveAsFlow()

        override suspend fun send(message: ClientMessage) {
            if (message !is ClientMessage.Text) return
            val t = message.turnId
            channel.send(AssistFrame.Message(ServerMessage.Status(t, "Searching the notes…")))
            delay(pieceDelayMs * 6)
            for (piece in answer.chunked(PIECE)) {
                channel.send(AssistFrame.Message(ServerMessage.TextDelta(t, piece)))
                delay(pieceDelayMs)
            }
            channel.send(AssistFrame.Message(ServerMessage.TextDone(t, answer)))
            store(message.conversationId, message.text)
            channel.send(AssistFrame.Message(ServerMessage.Done(t, conversationId = message.conversationId, messageId = "fx-a-$t")))
        }

        override suspend fun sendAudio(pcm: ByteArray) = Unit
        override suspend fun close() { channel.close() }
    }

    companion object {
        const val FIXTURE_LONG_CHAT = "fx-long"
        private const val PIECE = 14

        val FIXTURE_CHATS = listOf(
            HistoryConversation(id = FIXTURE_LONG_CHAT, title = "Kotlin example and checklist", preview = "A small Kotlin example, a checklist and a comparison table.", updatedAt = ago(600)),
            HistoryConversation(id = "fx-trip", title = "Weekend in the mountains", preview = "Pack layers, check the trail report and leave early.", updatedAt = ago(7200)),
            HistoryConversation(id = "fx-bills", title = "Utilities this month", preview = "Electricity is slightly up, water is flat.", updatedAt = ago(100_000)),
        )

        private fun ago(seconds: Long): Double = (kotlin.time.Clock.System.now().epochSeconds - seconds).toDouble()

        val FIXTURE_ANSWER = """
Here is a small example, then a checklist and a comparison.

## A tiny Kotlin function

```kotlin
fun greet(name: String?): String {
    val who = name?.trim().orEmpty().ifEmpty { "there" }
    return "Hello, ${'$'}who!"
}
```

It trims the input and falls back to a default when it is empty.

## Checklist

- Write the function
- Add a test for the empty case
  - and one for whitespace only
- Run the build

1. First, run the tests
2. Then ship it

## Comparison

| Option | Speed | Memory |
|--------|-------|--------|
| Plain list | fast | low |
| Sequence | lazy | lowest |
| Flow | async | medium |

| Level | Effort | Notes |
|-------|--------|-------|
| low | 1 | Quick answers, no planning needed |
| medium | 2 | Reasons a little before it answers, `fits` most chats |
| high | 3 | Works through a long problem step by step and double-checks the result before replying |

> A short quote to check the block style, with **bold**, *italic* and `inline code`.

That is all: ask me if you want the same in Swift.
""".trimIndent()
    }
}
