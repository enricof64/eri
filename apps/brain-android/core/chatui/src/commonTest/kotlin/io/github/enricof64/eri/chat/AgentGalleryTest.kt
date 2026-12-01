// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.agents.AgentGallery
import io.github.enricof64.eri.chat.agents.AgentsViewModel
import io.github.enricof64.eri.chat.agents.GalleryAction
import io.github.enricof64.eri.chat.agents.GalleryPick
import io.github.enricof64.eri.shared.history.ChatAgent
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.launch
import kotlinx.coroutines.test.UnconfinedTestDispatcher
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.setMain
import kotlin.test.AfterTest
import kotlin.test.BeforeTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

// The agent gallery (SPEC §17.6). Fictional data only.

class AgentGalleryTest {
    private fun ag(id: String, used: Double? = null, hidden: Boolean = false, shared: Boolean = false, editable: Boolean = true,
                   description: String = "", deletable: Boolean? = null, last: String? = null) =
        ChatAgent(id, name = id, description = description, lastUsedAt = used, hidden = hidden, shared = shared,
            editable = editable, deletable = deletable, lastConversationId = last)

    @Test fun foldAndSearch() {
        assertEquals("citta verde", AgentGallery.fold("  Città VERDE "))
        assertTrue(AgentGallery.matches("Chef", "Ricette e cottura", "COTTURA ricette"))
        assertTrue(AgentGallery.matches("Chef", "", ""))
        assertFalse(AgentGallery.matches("Chef", "Ricette", "chef viaggi"))
    }

    @Test fun sectionsRecentAllHidden() {
        val s = AgentGallery.sections(listOf(
            ag("Zeta", used = 10.0),
            ag("Alfa"),
            ag("Pub", used = 30.0, shared = true, editable = false),
            ag("Fam", shared = true),
            ag("Hid", used = 99.0, hidden = true),
            ChatAgent("Old", name = "Old", archived = true),
        ), query = "", assistantName = "ERI")
        assertEquals(listOf("Pub", "Zeta"), s.recent.map { it.id })
        assertEquals(listOf("Alfa", "Zeta", "Fam", "Pub"), s.all.map { it.id })
        assertEquals(listOf("Hid"), s.hidden.map { it.id })
        assertTrue(s.eri)
    }

    @Test fun searchingHidesRecentAndFiltersTheAssistant() {
        val list = listOf(ag("Chef", used = 5.0), ag("Viaggi", used = 6.0))
        val s = AgentGallery.sections(list, query = "chef", assistantName = "ERI")
        assertTrue(s.recent.isEmpty())
        assertEquals(listOf("Chef"), s.all.map { it.id })
        assertFalse(s.eri)
        assertTrue(AgentGallery.sections(list, query = "eri", assistantName = "ERI").eri)
        assertEquals(AgentGallery.RECENT_MAX,
            AgentGallery.sections((1..10).map { ag("a$it", used = it.toDouble()) }, "", "ERI").recent.size)
    }

    @Test fun actionsFollowServerFlags() {
        assertEquals(listOf(GalleryAction.EDIT, GalleryAction.DUPLICATE, GalleryAction.HIDE, GalleryAction.DELETE),
            AgentGallery.actions(ag("x")))
        assertEquals(listOf(GalleryAction.DUPLICATE, GalleryAction.SHOW),
            AgentGallery.actions(ag("x", editable = false, hidden = true, deletable = false)))
        assertEquals(listOf(GalleryAction.DUPLICATE, GalleryAction.HIDE, GalleryAction.DELETE),
            AgentGallery.actions(ag("x", editable = false, deletable = true)))
    }

    @Test fun pickNewChatOrResume() {
        val a = ag("x", last = "c1")
        assertEquals(GalleryPick.NewChat("x"), AgentGallery.pick(a, resume = false))
        assertEquals(GalleryPick.Resume("c1"), AgentGallery.pick(a, resume = true))
        assertEquals(GalleryPick.NewChat("y"), AgentGallery.pick(ag("y"), resume = true))
        assertEquals(GalleryPick.NewChat(null), AgentGallery.pick(null, resume = true))
    }
}

@OptIn(ExperimentalCoroutinesApi::class)
class AgentGalleryViewModelTest {
    private val source = FakeAgents()

    @BeforeTest fun setUp() { Dispatchers.setMain(UnconfinedTestDispatcher()) }
    @AfterTest fun tearDown() { Dispatchers.resetMain() }

    private fun vm() = AgentsViewModel(source, describe = { it.message ?: "error" })

    @Test fun hideShowMarkUsedAndDuplicate() = runTest {
        source.agents["p"] = ChatAgent("p", name = "Pub", shared = true, editable = false, visibility = "everyone")
        val v = vm()
        v.setHidden(v.find("p")!!, true)
        assertTrue(v.find("p")!!.hidden)
        v.setHidden(v.find("p")!!, false)
        assertFalse(v.find("p")!!.hidden)
        v.markUsed(v.find("p")!!, nowSeconds = 42.0)
        assertEquals(42.0, v.find("p")!!.lastUsedAt)
        assertEquals(listOf("p"), source.used)
        var copy: ChatAgent? = null
        v.duplicate(v.find("p")!!, "Copia di Pub") { copy = it }
        assertEquals("Copia di Pub", copy?.name)
        assertTrue(copy!!.editable)
        assertTrue(v.state.value.agents.any { it.id == copy!!.id })
    }

    @Test fun failedHideIsRolledBackWithANotice() = runTest {
        source.agents["p"] = ChatAgent("p", name = "Pub")
        val v = vm()
        val notices = mutableListOf<String>()
        val job = launch(UnconfinedTestDispatcher(testScheduler)) { v.notices.collect { notices += it } }
        source.fail = true
        v.setHidden(v.find("p")!!, true)
        assertFalse(v.find("p")!!.hidden)
        assertEquals(listOf("offline"), notices)
        job.cancel()
    }
}
