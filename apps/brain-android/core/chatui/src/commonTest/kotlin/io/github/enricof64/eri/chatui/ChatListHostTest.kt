// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui

import io.github.enricof64.eri.chatui.offline.AirplaneBackend
import io.github.enricof64.eri.shared.model.ClientMessage
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.runTest
import kotlin.test.AfterTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNotNull
import kotlin.test.assertTrue

/** The list of the chat controller is derived from the shared HistoryViewModel (SPEC 679 step 2). */
@OptIn(ExperimentalCoroutinesApi::class)
class ChatListHostTest {
    private val job = SupervisorJob()
    private val TestScope.scope get() = CoroutineScope(StandardTestDispatcher(testScheduler) + job)
    @AfterTest fun stop() { job.cancel() }

    private fun TestScope.controller(backend: ChatBackend) = ChatHost(
        backend = backend, scope = scope, hello = { ClientMessage.Hello(deviceId = "dev", appVersion = "1") },
        describe = { it.message ?: "failed" }, connectionLost = "lost",
    )

    @Test fun aListThatCannotBeReadSaysSoAndTheControllerKeepsWorking() = runTest {
        val gone = MutableStateFlow(true)
        val c = controller(AirplaneBackend(FixtureChatBackend(pieceDelayMs = 0, filters = true), gone))
        c.refreshList(); advanceUntilIdle()
        val s = c.state.value.list
        assertNotNull(s.error, "the failure is said, not a spinner")
        assertTrue(s.offline && !s.loaded && !s.loading)
        // the server answers again: the same controller reads the list (its scope was not taken down by the failure)
        gone.value = false
        c.refreshList(); advanceUntilIdle()
        assertTrue(c.state.value.list.loaded && c.state.value.list.items.isNotEmpty())
        assertFalse(c.state.value.list.offline)
    }

    @Test fun oneRefreshAsksTheBackendOnce() = runTest {
        var calls = 0
        val inner = FixtureChatBackend(pieceDelayMs = 0, filters = true)
        val counting = object : ChatBackend by inner {
            override suspend fun conversations(q: String?, view: ChatListView): List<io.github.enricof64.eri.shared.history.HistoryConversation> { calls++; return inner.conversations(q, view) }
        }
        val c = controller(counting)
        c.refreshList(); advanceUntilIdle()
        assertEquals(1, calls, "the pinned rows and the page come from one call")
        assertTrue(c.state.value.list.items.any { it.pinned })
    }
}
