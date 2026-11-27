package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.conversation.ConversationViewModel
import io.github.enricof64.eri.chat.conversation.HostTurn
import io.github.enricof64.eri.chat.conversation.TurnOptionsSource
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

/** A host whose composer owns the choices of a turn (the iOS chat) says them to the view model: one source of truth. */
class HostTurnOptionsTest {
    private class Composer(var turn: HostTurn) : TurnOptionsSource {
        var sentCount = 0
        override fun current() = turn
        override fun sent() { sentCount++; turn = turn.copy(deepResearch = false) }
    }

    private fun kotlinx.coroutines.test.TestScope.own() =
        CoroutineScope(coroutineContext[kotlin.coroutines.ContinuationInterceptor]!! + SupervisorJob())

    @Test fun theTurnCarriesWhatTheHostComposerSaysAndTheComposerIsToldItWentOut() = runTest {
        val history = FakeHistory()
        history.conversations["c1"] = conv("c1")
        val sockets = mutableListOf<FakeSocket>()
        val composer = Composer(HostTurn(model = "m-x", thinking = true, reasoningLevel = "high", deepResearch = true))
        val sc = own()
        val vm = ConversationViewModel(
            source = history, cache = InMemoryChatCache(), bus = ConversationBus(),
            connect = { h -> FakeSocket().also { sockets += it; it.send(h) } },
            hello = { sid -> ClientMessage.Hello(deviceId = "d", appVersion = "t", tts = false, sessionId = sid) },
            readAttachment = { a -> AttachmentBytes(a.name, a.mime, ByteArray(1)) },
            reasoningModel = null, texts = ConversationViewModel.Texts("closed", "no actions", "offline"),
            describe = { it.message ?: "error" }, scope = sc, turnOptions = composer,
        )
        vm.open("c1"); advanceUntilIdle()
        vm.send("question"); advanceUntilIdle()
        val t = sockets.flatMap { it.sent }.filterIsInstance<ClientMessage.Text>().single()
        assertEquals("m-x", t.model)
        assertEquals(true, t.thinking)
        assertEquals("high", t.reasoningLevel)
        assertEquals(ClientMessage.Text.MODE_DEEP_RESEARCH, t.mode)
        assertEquals(1, composer.sentCount)
        sc.cancel()
    }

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
