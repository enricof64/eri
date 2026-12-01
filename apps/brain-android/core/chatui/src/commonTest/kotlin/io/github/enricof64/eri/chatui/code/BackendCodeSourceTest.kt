// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui.code

import io.github.enricof64.eri.chat.code.CodeViewModel
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

/** Android's CodeViewModel runs over the iOS fixture backend through [BackendCodeSource] (SPEC 699.4). */
class BackendCodeSourceTest {
    private fun kotlinx.coroutines.test.TestScope.own() =
        CoroutineScope(coroutineContext[kotlin.coroutines.ContinuationInterceptor]!! + SupervisorJob())

    @Test fun theSharedViewModelListsAndOpensAFixtureSession() = runTest {
        val backend = FixtureCodeBackend()
        val source = BackendCodeSource(backend)
        val sessions = source.sessions()
        assertTrue(sessions.isNotEmpty())
        assertEquals(sessions.first().id, source.session(sessions.first().id).id)
        assertEquals(backend.catalog().projects.map { it.path }, source.projects().results.map { it.path })
        val sc = own()
        val vm = CodeViewModel(source, describe = { it.message ?: "error" }, scope = sc)
        vm.refresh(); advanceUntilIdle()
        assertTrue(vm.state.value.sessions.isNotEmpty())
        sc.cancel()
    }

    @Test fun whatABackendDoesNotOfferThrows() = runTest {
        val e = runCatching { BackendCodeSource(FixtureCodeBackend()).delete("x") }.exceptionOrNull()
        assertTrue(e is UnsupportedOperationException)
    }
}
