// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.artifacts.ArtifactLibraryViewModel
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.UnconfinedTestDispatcher
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.setMain
import kotlin.test.AfterTest
import kotlin.test.BeforeTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull

/** The "Artifacts" page: every artifact across conversations, paged, opened in its own conversation. */
@OptIn(ExperimentalCoroutinesApi::class)
class ArtifactLibraryTest {
    @BeforeTest fun setUp() { Dispatchers.setMain(UnconfinedTestDispatcher()) }
    @AfterTest fun tearDown() { Dispatchers.resetMain() }

    @Test fun pagesAndOpensTheNewestVersion() = runTest {
        val server = FakeArtifacts()
        val v = ArtifactLibraryViewModel(server, { it.message ?: "error" })
        v.refresh()
        assertEquals(listOf("chart-1", "code-1"), v.state.value.items.map { it.id })
        v.loadMore()
        assertEquals(listOf(null, 20.0), server.allRequests)
        assertEquals(listOf("chart-1", "code-1", "page-1"), v.state.value.items.map { it.id })
        assertNull(v.state.value.nextBefore)
        val ref = ArtifactLibraryViewModel.refOf(v.state.value.items.first())
        assertEquals(3, ref.version)
        assertEquals("c1", ref.conversationId)
    }
}
