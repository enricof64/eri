// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.conversation.ConversationViewModel
import io.github.enricof64.eri.chat.data.AttachmentBytes
import io.github.enricof64.eri.chat.data.ConversationBus
import io.github.enricof64.eri.chat.data.InMemoryChatCache
import io.github.enricof64.eri.chat.history.HistoryViewModel
import io.github.enricof64.eri.shared.model.ClientMessage
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.cancel
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

/** A host that owns its scope (the iOS chat host, a test scope) runs the view models in it, with no main dispatcher set. */
class ViewModelScopeTest {
    /** The test's dispatcher with a job of its own: cancelled by the view model's `onCleared`, not left running past the test. */
    private fun kotlinx.coroutines.test.TestScope.own() =
        kotlinx.coroutines.CoroutineScope(coroutineContext[kotlin.coroutines.ContinuationInterceptor]!! + kotlinx.coroutines.SupervisorJob())

    @Test fun theHistoryViewModelRunsInTheScopeItIsGiven() = runTest {
        val history = FakeHistory()
        history.conversations["c1"] = conv("c1")
        val sc = own()
        val vm = HistoryViewModel(history, InMemoryChatCache(), ConversationBus(), describe = { it.message ?: "error" }, scope = sc)
        advanceUntilIdle()
        assertTrue(vm.state.value.items.any { it.id == "c1" } || vm.state.value.pinned.any { it.id == "c1" })
        sc.cancel()
    }

    @Test fun theConversationViewModelRunsInTheScopeItIsGiven() = runTest {
        val history = FakeHistory()
        history.conversations["c1"] = conv("c1")
        val sockets = mutableListOf<FakeSocket>()
        val sc = own()
        val vm = ConversationViewModel(
            source = history, cache = InMemoryChatCache(), bus = ConversationBus(),
            connect = { h -> FakeSocket().also { sockets += it; it.send(h) } },
            hello = { sid -> ClientMessage.Hello(deviceId = "d", appVersion = "t", tts = false, sessionId = sid) },
            readAttachment = { a -> AttachmentBytes(a.name, a.mime, ByteArray(1)) },
            reasoningModel = null,
            texts = ConversationViewModel.Texts("closed", "no actions", "offline"),
            describe = { it.message ?: "error" },
            scope = sc,
        )
        vm.open("c1")
        advanceUntilIdle()
        assertEquals("c1", vm.state.value.conversation?.id)
        vm.send("hi")
        advanceUntilIdle()
        assertEquals(1, sockets.flatMap { it.sent }.filterIsInstance<ClientMessage.Text>().size)
        sc.cancel()
    }
}
