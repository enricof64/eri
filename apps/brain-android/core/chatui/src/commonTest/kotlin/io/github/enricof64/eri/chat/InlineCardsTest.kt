// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chatui.artifacts.ArtifactCardChannel
import io.github.enricof64.eri.chatui.artifacts.ArtifactViewerModel
import kotlinx.coroutines.CoroutineScope
import io.github.enricof64.eri.chatui.artifacts.InlineCardState
import io.github.enricof64.eri.chatui.artifacts.InlineCards
import io.github.enricof64.eri.chatui.artifacts.InlineWebViewBudget
import io.github.enricof64.eri.chat.conversation.Role
import io.github.enricof64.eri.chat.conversation.UiMessage
import io.github.enricof64.eri.shared.history.ArtifactRef
import io.github.enricof64.eri.shared.history.ChatStep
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
import kotlin.test.assertFalse
import kotlin.test.assertIs
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** OpenUI cards drawn inside the chat messages (#354): the pure rules and the view model's page cache. */
@OptIn(ExperimentalCoroutinesApi::class)
class InlineCardsTest {
    private val card = ArtifactRef("card-1", 2, "ui", "Riepilogo task", conversationId = "c1")
    private val chart = ArtifactRef("chart-1", 1, "chart", "Rainfall", conversationId = "c1")

    @BeforeTest fun setUp() { Dispatchers.setMain(UnconfinedTestDispatcher()) }
    @AfterTest fun tearDown() { Dispatchers.resetMain() }

    @Test fun onlyUiCardsAreInline() {
        assertTrue(InlineCards.isInline(card))
        assertFalse(InlineCards.isInline(chart))
        assertFalse(InlineCards.isInline(card.copy(type = "html")))
    }

    @Test fun pendingWhileMostraUiRunsAndNoCardYet() {
        val running = ChatStep(id = "s1", kind = "tool", name = "mostra_ui", status = "running")
        val m = UiMessage("local-1", Role.ASSISTANT, "", streaming = true, steps = listOf(running))
        assertTrue(InlineCards.pending(m))
        assertFalse(InlineCards.pending(m.copy(artifacts = listOf(card))))
        assertFalse(InlineCards.pending(m.copy(streaming = false)))
        assertFalse(InlineCards.pending(m.copy(steps = listOf(running.copy(status = "ok")))))
        assertFalse(InlineCards.pending(m.copy(steps = listOf(running.copy(name = "web_search")))))
    }

    @Test fun reportedHeightIsParsedAndCapped() {
        assertEquals(412, InlineCards.heightDp("412"))
        assertEquals(413, InlineCards.heightDp("412.2"))
        assertEquals(InlineCards.MIN_DP, InlineCards.heightDp("3"))
        assertEquals(600, InlineCards.heightDp("99999", maxDp = 600))
        assertEquals(500, InlineCards.heightDp("\"500\""))
        for (bad in listOf(null, "null", "0", "-4", "NaN", "abc", "")) assertNull(InlineCards.heightDp(bad), bad.toString())
        assertEquals(InlineCards.MAX_DP, InlineCards.maxDp(5000))
        assertEquals((844 * 0.85f).toInt(), InlineCards.maxDp(844))
        assertEquals(320, InlineCards.maxDp(200))
    }

    @Test fun fallbackTextIsTheCardsPlainAnswer() {
        assertEquals("Tre task oggi.", InlineCards.text("""{"openui":"x","testo":"Tre task oggi."}"""))
        assertEquals("", InlineCards.text("not json"))
        assertEquals("", InlineCards.text("""{"testo":5}"""))
    }

    @Test fun budgetKeepsAtMostThreeWebViewsTheMostRecent() {
        val b = InlineWebViewBudget(3)
        assertNull(b.acquire("a")); assertNull(b.acquire("b")); assertNull(b.acquire("c"))
        assertEquals("a", b.acquire("d"))                      // the oldest loses its WebView
        assertEquals(setOf("b", "c", "d"), b.alive.value)
        assertNull(b.acquire("b"))                             // already alive: just the most recent now
        assertEquals("c", b.acquire("a"))                      // so c is the oldest
        assertEquals(setOf("d", "b", "a"), b.alive.value)
        b.release("d")
        assertEquals(setOf("b", "a"), b.alive.value)
        b.release("zz")
        assertEquals(2, b.alive.value.size)
    }

    @Test fun trimDropsTheOldestPages() {
        val m = (1..30).associate { "k$it" to it }
        val t = InlineCards.trim(m, 24)
        assertEquals(24, t.size)
        assertFalse("k1" in t)
        assertTrue("k30" in t)
    }

    @Test fun pagesAreRenderedOncePerVersionAndTheme() = runTest {
        val server = FakeArtifacts()
        val vm = ArtifactViewerModel(CoroutineScope(UnconfinedTestDispatcher()), server, { it.message ?: "error" }, lang = "it", theme = "dark")
        vm.loadInline(card)
        vm.loadInline(card)
        assertEquals(listOf("card-1@2/dark/it"), server.renders)
        assertIs<InlineCardState.Ready>(vm.inline.value[vm.inlineKey(card)])
        vm.setTheme(dark = false)
        vm.loadInline(card)
        assertEquals("card-1@2/dark/it card-1@2/light/it", server.renders.joinToString(" "))
        assertEquals(InlineCards.key("card-1", 2, "light"), vm.inlineKey(card))
    }

    @Test fun aPageThatCannotBeRenderedBecomesTextAndCanBeRetried() = runTest {
        val server = FakeArtifacts().apply { failRender = true }
        val vm = ArtifactViewerModel(CoroutineScope(UnconfinedTestDispatcher()), server, { it.message ?: "error" }, lang = "it")
        vm.loadInline(card)
        val st = vm.inline.value[vm.inlineKey(card)]
        assertIs<InlineCardState.Failed>(st)
        assertEquals("offline", st.error)
        vm.loadInline(card)                                  // no retry asked: nothing again
        assertEquals(1, server.renders.size)
        server.failRender = false
        vm.loadInline(card, retry = true)
        assertIs<InlineCardState.Ready>(vm.inline.value[vm.inlineKey(card)])
    }

    @Test fun anInlineCardsActionIsBoundToThatCard() = runTest {
        val calls = mutableListOf<String>()
        val server = object : io.github.enricof64.eri.chatui.artifacts.ArtifactSource by FakeArtifacts() {
            override suspend fun cardAction(id: String, version: Int, action: String, form: Map<String, String>): String {
                calls += "$id@$version:$action"
                return "created"
            }
        }
        val vm = ArtifactViewerModel(CoroutineScope(UnconfinedTestDispatcher()), server, { it.message ?: "error" }, lang = "it")
        assertEquals("created", vm.cardAction(card, ArtifactCardChannel.Message.Action("a1", emptyMap())))
        assertEquals(listOf("card-1@2:a1"), calls)
        // the viewer is closed: the viewer's own path has no card to act on
        assertEquals("failed", vm.cardAction(ArtifactCardChannel.Message.Action("a1", emptyMap())))
    }
}
