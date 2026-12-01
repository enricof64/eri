// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui.artifacts

import io.github.enricof64.eri.shared.history.ArtifactSummary
import kotlinx.coroutines.CoroutineScope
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
import kotlin.test.assertTrue

/** The «Artifacts» page: every artifact across conversations, paged, searched on what is loaded, opened in its own conversation. */
@OptIn(ExperimentalCoroutinesApi::class)
class ArtifactLibraryModelTest {
    @BeforeTest fun setUp() { Dispatchers.setMain(UnconfinedTestDispatcher()) }
    @AfterTest fun tearDown() { Dispatchers.resetMain() }

    private fun model(server: ArtifactSource) = ArtifactLibraryModel(CoroutineScope(UnconfinedTestDispatcher()), server, { it.message ?: "error" })

    @Test fun pagesAndOpensTheNewestVersion() = runTest {
        val server = FakeArtifacts()
        val v = model(server)
        v.refresh()
        assertEquals(listOf("chart-1", "code-1"), v.state.value.items.map { it.id })
        v.loadMore()
        assertEquals(listOf(null, 20.0), server.allRequests)
        assertEquals(listOf("chart-1", "code-1", "page-1"), v.state.value.items.map { it.id })
        assertNull(v.state.value.nextBefore)
        val ref = ArtifactLibraryModel.refOf(v.state.value.items.first())
        assertEquals(3, ref.version)
        assertEquals("c1", ref.conversationId)
    }

    @Test fun searchFiltersWhatIsLoadedAndSurvivesARefresh() = runTest {
        val v = model(FakeArtifacts())
        v.refresh()
        v.setQuery("garden")
        assertEquals(listOf("chart-1"), v.state.value.visible.map { it.id }, "matches the conversation title")
        v.setQuery("KOTLIN sort")
        assertEquals(listOf("code-1"), v.state.value.visible.map { it.id }, "every word, any case, title and language")
        v.setQuery("nothing like this")
        assertTrue(v.state.value.visible.isEmpty())
        v.refresh()
        assertEquals("nothing like this", v.state.value.query)
        v.setQuery("")
        assertEquals(2, v.state.value.visible.size)
    }

    @Test fun searchRulesAreWordWise() {
        val a = ArtifactSummary("x", "chart", title = "Rainfall by month", conversationTitle = "Garden")
        assertTrue(ArtifactSearch.matches(a, "rain  month"))
        assertTrue(ArtifactSearch.matches(a, "chart"))
        assertTrue(ArtifactSearch.matches(a, "   "))
        assertEquals(false, ArtifactSearch.matches(a, "rain tomato"))
    }

    @Test fun theFixtureServesEverySampleKind() = runTest {
        val src = FixtureArtifactSource()
        val v = model(src)
        v.refresh()
        assertEquals(7, v.state.value.items.size)
        assertEquals(ArtifactFixtures.PAGE, v.state.value.items.first().id, "newest first")
    }
}
