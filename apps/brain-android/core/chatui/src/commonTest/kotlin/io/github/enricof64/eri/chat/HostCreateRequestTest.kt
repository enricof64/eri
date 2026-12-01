// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.conversation.ConversationViewModel
import io.github.enricof64.eri.chat.data.AttachmentBytes
import io.github.enricof64.eri.chat.data.ConversationBus
import io.github.enricof64.eri.chat.data.InMemoryChatCache
import io.github.enricof64.eri.shared.history.ConversationCreate
import io.github.enricof64.eri.shared.model.ClientMessage
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

/** A host says what creates the chat of a first message (the iOS work chats). */
class HostCreateRequestTest {
    private fun kotlinx.coroutines.test.TestScope.own() =
        CoroutineScope(coroutineContext[kotlin.coroutines.ContinuationInterceptor]!! + SupervisorJob())

    @Test fun theHostCreatesTheChatOfTheFirstMessage() = runTest {
        val history = FakeHistory()
        val sockets = mutableListOf<FakeSocket>()
        val sc = own()
        val vm = ConversationViewModel(
            source = history, cache = InMemoryChatCache(), bus = ConversationBus(),
            connect = { h -> FakeSocket().also { sockets += it; it.send(h) } },
            hello = { sid -> ClientMessage.Hello(deviceId = "d", appVersion = "t", tts = false, sessionId = sid) },
            readAttachment = { a -> AttachmentBytes(a.name, a.mime, ByteArray(1)) },
            reasoningModel = null, texts = ConversationViewModel.Texts("closed", "no actions", "offline"),
            describe = { it.message ?: "error" }, scope = sc,
            createRequest = { ConversationCreate(projectId = "p-host", agentId = "a-host") },
        )
        vm.newChat(); advanceUntilIdle()
        vm.send("first"); advanceUntilIdle()
        val created = history.conversations.values.single()
        assertEquals("p-host", created.projectId)
        assertTrue(sockets.flatMap { it.sent }.filterIsInstance<ClientMessage.Text>().isNotEmpty())
        sc.cancel()
    }
}
